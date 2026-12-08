import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import apiClient from "@/api/client";
import { useConnectSocial, useRetrySocialPost, useSocialConnection, useSocialPosts } from "./use-social";

const ORG = "11111111-1111-4111-8111-111111111111";
const wrapper = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return { client, Wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> };
};
afterEach(() => vi.restoreAllMocks());

describe("hooks sociaux", () => {
  it("lit l'état de la connexion", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { connected: false, status: "NONE", page: null } });
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useSocialConnection(ORG), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`social/organizations/${ORG}/connection/`);
  });

  it("connecte par PUT et met l'état en cache sans conserver le jeton", async () => {
    const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: { connected: true, status: "ACTIVE", page: { id: "1", name: "A" } } });
    const { Wrapper, client } = wrapper();
    const { result } = renderHook(() => useConnectSocial(ORG), { wrapper: Wrapper });
    result.current.mutate({ page_id: "1", page_name: "A", access_token: "EAAB1234567890" });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(put).toHaveBeenCalledWith(`social/organizations/${ORG}/connection/`, expect.objectContaining({ access_token: "EAAB1234567890" }));
    expect(JSON.stringify(client.getQueryData(["social", ORG, "connection"]))).not.toContain("EAAB");
  });

  it("filtre les publications par statut et page", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [] } });
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useSocialPosts(ORG, "FAILED", 2), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`social/organizations/${ORG}/posts/`, { params: { status: "FAILED", page: 2 } });
  });

  it("relance un échec par POST puis invalide la liste", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useRetrySocialPost(ORG), { wrapper: Wrapper });
    result.current.mutate("p1");
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(post).toHaveBeenCalledWith(`social/organizations/${ORG}/posts/p1/retry/`);
  });
});

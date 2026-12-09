import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { useCloseTicket, useGuestTicket, useHelpArticles, useReplyTicket } from "./use-support";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>{children}</QueryClientProvider>
);

afterEach(() => vi.restoreAllMocks());

describe("use-support", () => {
  it("filtre les articles par catégorie, recherche et FAQ", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [] } });
    const { result } = renderHook(() => useHelpArticles({ category: "compte", q: "mot", faq: true }), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("support/help/articles/", { params: { page: 1, category: "compte", q: "mot", faq: 1 } });
  });

  it("envoie le jeton du visiteur dans X-Support-Token", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { id: "t1", messages: [] } });
    const { result } = renderHook(() => useGuestTicket("t1", "tok"), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("support/tickets/guest/t1/", { headers: { "X-Support-Token": "tok" } });
  });

  it("répond via l'URL membre ou visiteur et ferme la demande", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const member = renderHook(() => useReplyTicket("t1"), { wrapper });
    await act(() => member.result.current.mutateAsync("Bonjour"));
    expect(post).toHaveBeenCalledWith("support/tickets/t1/messages/", { body: "Bonjour" }, undefined);
    const guest = renderHook(() => useReplyTicket("t1", "tok"), { wrapper });
    await act(() => guest.result.current.mutateAsync("Re"));
    expect(post).toHaveBeenCalledWith("support/tickets/guest/t1/messages/", { body: "Re" }, { headers: { "X-Support-Token": "tok" } });
    const close = renderHook(() => useCloseTicket("t1"), { wrapper });
    await act(() => close.result.current.mutateAsync());
    expect(post).toHaveBeenCalledWith("support/tickets/t1/close/");
  });
});

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { useFavorites, useTrash } from "./use-account";

const session = vi.hoisted(() => ({ isAuthenticated: true }));
vi.mock("@/contexts/AuthContext", () => ({ ME_QUERY_KEY: ["accounts", "me"], useAuth: () => session }));

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
);

beforeEach(() => vi.restoreAllMocks());

describe("listes privées du compte (SEC-SESSION)", () => {
  it.each([
    ["useTrash", useTrash, "marketplace/posts/trash/"],
    ["useFavorites", useFavorites, "marketplace/favorites/"],
  ])("%s : lue seulement avec une session", async (_name, useList, url) => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: [] });
    session.isAuthenticated = false;
    renderHook(() => useList(), { wrapper });
    await act(async () => void (await new Promise((done) => setTimeout(done, 20))));
    expect(get).not.toHaveBeenCalled();

    session.isAuthenticated = true;
    renderHook(() => useList(), { wrapper });
    await waitFor(() => expect(get).toHaveBeenCalledExactlyOnceWith(url));
  });
});

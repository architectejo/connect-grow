import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { PurchaseBody } from "@/api/types";
import { useCreatePurchase, usePurchaseTracking } from "./use-billing";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const body: PurchaseBody = { product_code: "PLAN_PRO_DEMO", currency: "USD", payment: { method: "MPESA", msisdn: "+243810000001" } };
const networkError = { isAxiosError: true };
const conflict = { isAxiosError: true, response: { status: 409, data: { code: "idempotency_conflict" }, headers: {} } };

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const keyOf = (call: unknown[]) => (call[2] as { headers: Record<string, string> }).headers["Idempotency-Key"];

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(() => {
  onlineManager.setOnline(true);
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useCreatePurchase", () => {
  const send = async (result: ReturnType<typeof useCreatePurchase>, next: PurchaseBody) => {
    await act(async () => {
      await result.mutateAsync(next).catch(() => {});
    });
  };

  it("rejoue la même clé après une coupure réseau, une nouvelle après un succès", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(networkError).mockResolvedValue({ data: { id: "p1" } });
    const { result } = renderHook(() => useCreatePurchase(), { wrapper });
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(1); // aucune relance automatique
    await send(result.current, body);
    expect(keyOf(post.mock.calls[1])).toBe(keyOf(post.mock.calls[0]));
    await send(result.current, body);
    expect(keyOf(post.mock.calls[2])).not.toBe(keyOf(post.mock.calls[1]));
  });

  it("change de clé si le corps change ou après un refus définitif", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(networkError).mockRejectedValueOnce(conflict).mockResolvedValue({ data: { id: "p1" } });
    const { result } = renderHook(() => useCreatePurchase(), { wrapper });
    await send(result.current, body);
    const other: PurchaseBody = { ...body, currency: "CDF" };
    await send(result.current, other);
    expect(keyOf(post.mock.calls[1])).not.toBe(keyOf(post.mock.calls[0]));
    await send(result.current, other);
    expect(keyOf(post.mock.calls[2])).not.toBe(keyOf(post.mock.calls[1]));
  });

  it("part tout de suite hors ligne (jamais en pause) et le numéro quitte le cache à la sortie de l'écran", async () => {
    onlineManager.setOnline(false);
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(networkError);
    const { result, unmount } = renderHook(() => useCreatePurchase(), { wrapper });
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(1);
    unmount();
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(client.getMutationCache().getAll()).toHaveLength(0);
    expect(JSON.stringify(client.getQueryCache().getAll().map((q) => [q.queryKey, q.state.data]))).not.toContain("810000001");
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("810000001");
  });
});

describe("usePurchaseTracking", () => {
  const purchase = (status: string, entitlement: string) => ({
    id: "p1",
    payment: { status, status_reason: "", is_final: status !== "PENDING", is_paid: status === "SUCCESSFUL" },
    entitlement: { status: entitlement },
  });
  const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  it("relit toutes les 3 s puis s'arrête une fois le droit actif", async () => {
    vi.useFakeTimers();
    const get = vi
      .spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: purchase("PENDING", "PENDING") })
      .mockResolvedValue({ data: purchase("SUCCESSFUL", "ACTIVE") });
    renderHook(() => usePurchaseTracking("p1"), { wrapper });
    await advance(10);
    expect(get).toHaveBeenCalledTimes(1);
    await advance(3100);
    expect(get).toHaveBeenCalledTimes(2);
    await advance(20_000);
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("arrête le suivi après 10 minutes et permet de le reprendre", async () => {
    vi.useFakeTimers();
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: purchase("PENDING", "PENDING") });
    const { result } = renderHook(() => usePurchaseTracking("p1"), { wrapper });
    await advance(10 * 60 * 1000 + 100);
    expect(result.current.timedOut).toBe(true);
    const calls = get.mock.calls.length;
    await advance(30_000);
    expect(get).toHaveBeenCalledTimes(calls);
    act(() => result.current.resume());
    await advance(3100);
    expect(result.current.timedOut).toBe(false);
    expect(get.mock.calls.length).toBeGreaterThan(calls + 1);
  });
});

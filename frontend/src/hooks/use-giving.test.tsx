import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { DonationBody } from "@/api/types";
import { useCreateDonation, useDonationTracking } from "./use-campaigns";
import { useRenewSubscription, useSubscribe } from "./use-subscriptions";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const body: DonationBody = { amount: "25.00", currency: "USD", anonymous: false, payment: { method: "MPESA", msisdn: "+243810000001" } };
const networkError = { isAxiosError: true };
const refused = { isAxiosError: true, response: { status: 409, data: { code: "campaign_not_open" }, headers: {} } };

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

describe("useCreateDonation", () => {
  const send = async (result: ReturnType<typeof useCreateDonation>, next: DonationBody) => {
    await act(async () => {
      await result.mutateAsync(next).catch(() => {});
    });
  };

  it("rejoue la même clé après une coupure réseau, une nouvelle après un succès, sans relance automatique", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(networkError).mockResolvedValue({ data: { id: "d1" } });
    const { result } = renderHook(() => useCreateDonation("c1"), { wrapper });
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(1);
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(2);
    expect(keyOf(post.mock.calls[1])).toBe(keyOf(post.mock.calls[0]));
    expect(post.mock.calls[0][0]).toBe("campaigns/c1/donations/");
    await send(result.current, body);
    expect(keyOf(post.mock.calls[2])).not.toBe(keyOf(post.mock.calls[0]));
  });

  it("change de clé après un refus définitif et quand le montant change", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(refused).mockResolvedValue({ data: { id: "d1" } });
    const { result } = renderHook(() => useCreateDonation("c1"), { wrapper });
    await send(result.current, body);
    await send(result.current, body);
    expect(keyOf(post.mock.calls[1])).not.toBe(keyOf(post.mock.calls[0]));
    await send(result.current, { ...body, amount: "30.00" });
    expect(keyOf(post.mock.calls[2])).not.toBe(keyOf(post.mock.calls[1]));
  });

  it("envoie le don même hors ligne (jamais mis en pause ni en file)", async () => {
    onlineManager.setOnline(false);
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "d1" } });
    const { result } = renderHook(() => useCreateDonation("c1"), { wrapper });
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("n'envoie que le corps du don, jamais de champ de statut ou de paiement réussi", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "d1" } });
    const { result } = renderHook(() => useCreateDonation("c1"), { wrapper });
    await send(result.current, body);
    expect(Object.keys(post.mock.calls[0][1] as object).sort()).toEqual(["amount", "anonymous", "currency", "payment"]);
  });
});

describe("abonnements : souscription et renouvellement", () => {
  it("souscrit sans montant, avec une clé d'idempotence, sur la route de la formule", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "s1" } });
    const { result } = renderHook(() => useSubscribe("p1"), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ payment: { method: "AIRTEL_MONEY", msisdn: "+243990000001" } });
    });
    expect(post.mock.calls[0][0]).toBe("subscriptions/plans/p1/subscribe/");
    expect(post.mock.calls[0][1]).toEqual({ payment: { method: "AIRTEL_MONEY", msisdn: "+243990000001" } });
    expect(keyOf(post.mock.calls[0])).toMatch(/^[A-Za-z0-9_:.-]{8,100}$/);
  });

  it("renouvelle sur la route de l'abonnement, sans relance après une coupure", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(networkError);
    const { result } = renderHook(() => useRenewSubscription("s1"), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ payment: { method: "MPESA", msisdn: "+243810000001" } }).catch(() => {});
    });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][0]).toBe("subscriptions/mine/s1/renew/");
  });
});

describe("useDonationTracking", () => {
  it("relit le don tant qu'il est en attente puis s'arrête à la confirmation du serveur", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { id: "d1", status: "PENDING_PAYMENT", payment: null } })
      .mockResolvedValue({ data: { id: "d1", status: "CONFIRMED", payment: null } });
    const { result } = renderHook(() => useDonationTracking("d1"), { wrapper });
    await waitFor(() => expect(result.current.query.data?.status).toBe("PENDING_PAYMENT"));
    expect(get.mock.calls[0][0]).toBe("campaigns/donations/d1/");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    await waitFor(() => expect(result.current.query.data?.status).toBe("CONFIRMED"));
    const calls = get.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(get.mock.calls.length).toBe(calls);
  });
});

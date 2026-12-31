import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { EventOrderBody } from "@/api/types";
import { useCheckIn, useCreateOrder, useEventCalendar, useEventCategories, useEvents } from "./use-events";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const body: EventOrderBody = { ticket_type_id: "t1", quantity: 2, payment: { method: "MPESA", msisdn: "+243810000001" } };
const networkError = { isAxiosError: true };
const soldOut = { isAxiosError: true, response: { status: 409, data: { code: "sold_out", remaining: 1 }, headers: {} } };

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const keyOf = (call: unknown[]) => (call[2] as { headers: Record<string, string> }).headers["Idempotency-Key"];

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(() => {
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

describe("useCreateOrder", () => {
  const send = async (result: ReturnType<typeof useCreateOrder>, next: EventOrderBody) => {
    await act(async () => {
      await result.mutateAsync(next).catch(() => {});
    });
  };

  it("envoie une clé d'idempotence et jamais de montant", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "o1" } });
    const { result } = renderHook(() => useCreateOrder("e1"), { wrapper });
    await send(result.current, body);
    expect(post.mock.calls[0][0]).toBe("events/e1/orders/");
    expect(keyOf(post.mock.calls[0])).toMatch(/^[A-Za-z0-9_:.-]{8,100}$/);
    expect(JSON.stringify(post.mock.calls[0][1])).not.toMatch(/amount|price|total/);
  });

  it("rejoue la même clé après une coupure réseau, en change après un succès", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(networkError).mockResolvedValue({ data: { id: "o1" } });
    const { result } = renderHook(() => useCreateOrder("e1"), { wrapper });
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(1); // aucune relance automatique
    await send(result.current, body);
    expect(keyOf(post.mock.calls[1])).toBe(keyOf(post.mock.calls[0]));
    await send(result.current, body);
    expect(keyOf(post.mock.calls[2])).not.toBe(keyOf(post.mock.calls[1]));
  });

  it("change de clé après un refus définitif ou si la quantité change", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(soldOut).mockResolvedValue({ data: { id: "o1" } });
    const { result } = renderHook(() => useCreateOrder("e1"), { wrapper });
    await send(result.current, body);
    await send(result.current, body);
    expect(keyOf(post.mock.calls[1])).not.toBe(keyOf(post.mock.calls[0]));
    await send(result.current, { ...body, quantity: 3 });
    expect(keyOf(post.mock.calls[2])).not.toBe(keyOf(post.mock.calls[1]));
  });

  it("part tout de suite hors ligne (jamais mis en pause)", async () => {
    onlineManager.setOnline(false);
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(networkError);
    const { result } = renderHook(() => useCreateOrder("e1"), { wrapper });
    await send(result.current, body);
    expect(post).toHaveBeenCalledTimes(1);
  });
});

describe("useCheckIn", () => {
  it("envoie le jeton une seule fois, sans relance, même hors ligne, et ne le garde pas", async () => {
    onlineManager.setOnline(false);
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(networkError);
    const { result, unmount } = renderHook(() => useCheckIn("e1"), { wrapper });
    await act(async () => {
      await result.current.mutateAsync("CPT1.abc.def").catch(() => {});
    });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith("events/manage/e1/check-in/", { token: "CPT1.abc.def" }, { timeout: 10_000 });
    unmount();
    await vi.waitFor(() => expect(client.getMutationCache().getAll()).toHaveLength(0)); // gcTime 0 : rien ne reste en mémoire
  });
});

describe("lectures publiques", () => {
  it("la liste envoie seulement les filtres renseignés", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [] } });
    renderHook(() => useEvents({ city: "c1", commune: "", free: "true", when: "upcoming" }), { wrapper });
    await vi.waitFor(() => expect(get).toHaveBeenCalled());
    expect(get).toHaveBeenCalledWith("events/", { params: { city: "c1", free: "true", when: "upcoming" } });
  });

  it("la catégorie part avec les autres filtres et a sa propre entrée de cache, en liste et en calendrier (ECA-06-S1)", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [], days: [] } });
    const { rerender } = renderHook(
      ({ category }) => {
        useEvents({ city: "c1", free: "true", when: "past", category });
        useEventCalendar({ city: "c1", month: "2026-12", free: "true", category });
      },
      { wrapper, initialProps: { category: "" } },
    );
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    rerender({ category: "culture" });
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(4));
    expect(get).toHaveBeenCalledWith("events/", { params: { city: "c1", free: "true", when: "past" } });
    expect(get).toHaveBeenCalledWith("events/", { params: { city: "c1", free: "true", when: "past", category: "culture" } });
    expect(get).toHaveBeenCalledWith("events/calendar/", { params: { city: "c1", month: "2026-12", free: "true" } });
    expect(get).toHaveBeenCalledWith("events/calendar/", { params: { city: "c1", month: "2026-12", free: "true", category: "culture" } });
  });

  it("les catégories sont lues en une page, une seule fois pour deux écrans", async () => {
    const results = [{ id: "k1", name: "Culture", slug: "culture", description: "" }];
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 1, next: null, previous: null, results } });
    const { result } = renderHook(() => useEventCategories(), { wrapper });
    await vi.waitFor(() => expect(result.current.data).toEqual(results));
    renderHook(() => useEventCategories(), { wrapper });
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith("events/categories/", { params: { page_size: 100 } });
  });

  it("le calendrier attend d'avoir une ville", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { days: [] } });
    const { rerender } = renderHook(({ city }) => useEventCalendar({ city, month: "2026-12" }), { wrapper, initialProps: { city: "" } });
    expect(get).not.toHaveBeenCalled();
    rerender({ city: "c1" });
    await vi.waitFor(() => expect(get).toHaveBeenCalledWith("events/calendar/", { params: { city: "c1", month: "2026-12" } }));
  });

  it("le calendrier transmet l'organisation valide et ignore une valeur invalide", async () => {
    const ORG = "11111111-2222-4333-8444-555555555555";
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { days: [] } });
    renderHook(() => useEventCalendar({ city: "c1", month: "2026-12", organization: "pas-un-uuid" }), { wrapper });
    renderHook(() => useEventCalendar({ city: "c1", month: "2026-12", organization: ORG }), { wrapper });
    await vi.waitFor(() => expect(get).toHaveBeenCalledWith("events/calendar/", { params: { city: "c1", month: "2026-12", organization: ORG } }));
    expect(get).toHaveBeenCalledTimes(1);
  });
});

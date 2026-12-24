import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { StatsExportError, useContextStats, useOfferStats, usePromotionStats, useStatsExport } from "./use-stats";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: { type: "ORGANIZATION", id: "o1" } }) }));

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(() => vi.restoreAllMocks());

describe("lectures", () => {
  it("lit le profil actif avec la période, une offre avec la période, une promotion sans période", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ok: true } });
    renderHook(() => useContextStats(7), { wrapper });
    renderHook(() => useOfferStats("abc", 90), { wrapper });
    renderHook(() => usePromotionStats("def"), { wrapper });
    await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
    expect(get).toHaveBeenCalledWith("stats/context/", { params: { days: 7 } });
    expect(get).toHaveBeenCalledWith("stats/offers/abc/", { params: { days: 90 } });
    expect(get).toHaveBeenCalledWith("stats/promotions/def/");
  });

  it("ne lit rien sans identifiant ou si la lecture est désactivée", () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: {} });
    renderHook(() => useOfferStats(undefined, 30), { wrapper });
    renderHook(() => usePromotionStats(undefined), { wrapper });
    renderHook(() => useContextStats(30, false), { wrapper });
    expect(get).not.toHaveBeenCalled();
  });
});

describe("useStatsExport", () => {
  beforeEach(() => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
  });

  it("télécharge le CSV avec le client authentifié en blob et déclenche l'enregistrement", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: new Blob(["a;b"]), headers: { "content-disposition": 'attachment; filename="statistiques-offer-2026-12-07.csv"' } });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const { result } = renderHook(() => useStatsExport(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ path: "stats/offers/abc/export/", days: 7, fallbackName: "x.csv" });
    });
    expect(get).toHaveBeenCalledWith("stats/offers/abc/export/", {
      params: { days: 7 },
      responseType: "blob",
      headers: { Accept: "text/csv, application/json" }, // `text/csv` seul : 406 du serveur
    });
    expect(click).toHaveBeenCalledTimes(1);
  });

  it.each([
    [403, { code: "plan_required" }, "plan"],
    [403, { code: "DENY_PERMISSION" }, "forbidden"],
    [429, {}, "rateLimited"],
  ])("%s %j : erreur « %s », sans relance automatique", async (status, data, kind) => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValue({ isAxiosError: true, response: { status, data, headers: {} } });
    const { result } = renderHook(() => useStatsExport(), { wrapper });
    await act(async () => {
      await result.current.mutateAsync({ path: "stats/context/export/", fallbackName: "x.csv" }).catch(() => {});
    });
    await waitFor(() => expect(result.current.error).toBeInstanceOf(StatsExportError));
    expect((result.current.error as StatsExportError).kind).toBe(kind);
    expect(get).toHaveBeenCalledTimes(1);
  });
});

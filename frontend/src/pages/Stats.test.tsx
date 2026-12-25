import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { ContextStats, OfferStats, PromotionStats, StatsComparison } from "@/api/types";
import Stats from "./Stats";
import OfferStatsPage from "./OfferStats";
import PromotionStatsPage from "./PromotionStats";

const state = vi.hoisted(() => ({ capabilities: ["stats.view"] as string[] }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: { type: "ORGANIZATION", id: "o1", name: "Fleuve Informatique", role: "OWNER", confirmed: true, capabilities: state.capabilities } }),
  useCan: (c: string) => state.capabilities.includes(c),
}));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const cmp = (current: number, previous: number): StatsComparison => ({
  current,
  previous,
  change_percent: previous === 0 ? null : Math.round(((current - previous) / previous) * 1000) / 10,
});
const period = { days: 30, from: "2026-11-08", to: "2026-12-07" };
const prev = { days: 30, from: "2026-10-09", to: "2026-11-07" };
const sponsored = (impressions = 300): ContextStats["sponsored"] => ({
  label: "Sponsorisé",
  series: [{ date: "2026-12-07", impressions, clicks: impressions / 10 }],
  totals: { impressions: cmp(impressions, 0), clicks: cmp(impressions / 10, 0) },
  promotions: impressions
    ? [{ id: "pr1", status: "ACTIVE", target_type: "OFFER", target_id: "o9", starts_at: "2026-11-27T09:00:00Z", ends_at: "2026-12-27T09:00:00Z", impressions, clicks: impressions / 10 }]
    : [],
});
const contextStats = (over: Partial<ContextStats> = {}): ContextStats => ({
  scope: "context",
  context: { type: "ORGANIZATION", id: "o1" },
  name: "Fleuve Informatique",
  period,
  previous_period: prev,
  series: [
    { date: "2026-12-06", views: 12, contacts: 1, shares: 0, favorites: 0, new_followers: 1 },
    { date: "2026-12-07", views: 40, contacts: 2, shares: 1, favorites: 1, new_followers: 0 },
  ],
  totals: { views: cmp(52, 26), contacts: cmp(3, 0), shares: cmp(1, 1), favorites: cmp(1, 2), new_followers: cmp(1, 0) },
  followers_total: 4,
  top_offers: [{ id: "o9", title: "Générateur 5 kVA", views: 120, contacts: 6 }],
  sponsored: sponsored(),
  csv_export: { allowed: true },
  ...over,
});

const renderAt = (path: string, element: ReactNode, route: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  state.capabilities = ["stats.view"];
});
afterEach(() => vi.restoreAllMocks());

const mockGet = (handler: (url: string, config?: { params?: Record<string, unknown> }) => unknown) =>
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string, config) => {
    const out = handler(url, config as { params?: Record<string, unknown> });
    if (out instanceof Error || (out && typeof out === "object" && "response" in (out as object))) throw out;
    return { data: out };
  });

describe("statistiques du profil actif", () => {
  it("affiche les tuiles avec comparaison, le top 5, et un bloc Sponsorisé séparé et libellé", async () => {
    mockGet(() => contextStats());
    renderAt("/stats", <Stats />, "/stats");
    const organic = await screen.findByRole("region", { name: "Activité de votre visibilité" });
    expect(within(organic).getByText("Vues", { selector: "p" })).toBeInTheDocument();
    expect(within(organic).getByText("En hausse de 100 %")).toBeInTheDocument();
    expect(within(organic).getAllByText("Nouveau : rien sur la période précédente").length).toBeGreaterThan(0);
    expect(within(organic).getByText("Abonnés au total", { selector: "p" })).toBeInTheDocument();
    // Les affichages et clics n'entrent jamais dans les statistiques organiques
    expect(within(organic).queryByText("Affichages", { selector: "p" })).not.toBeInTheDocument();

    const sponsoredRegion = screen.getByRole("region", { name: /Statistiques des emplacements/ });
    expect(within(sponsoredRegion).getAllByText("Sponsorisé").length).toBeGreaterThan(0);
    expect(within(sponsoredRegion).getByText("Affichages", { selector: "p" })).toBeInTheDocument();
    expect(within(sponsoredRegion).getByText("Taux de clic")).toBeInTheDocument();
    expect(within(sponsoredRegion).getByRole("link", { name: "Détail de la promotion" })).toHaveAttribute("href", "/stats/promotions/pr1");

    expect(screen.getByRole("link", { name: "Statistiques de « Générateur 5 kVA »" })).toHaveAttribute("href", "/stats/offers/o9");
    expect(screen.queryByText(/score de confiance/i)).not.toBeInTheDocument();
  });

  it("propose un tableau équivalent au graphique, avec les valeurs jour par jour", async () => {
    mockGet(() => contextStats());
    renderAt("/stats", <Stats />, "/stats");
    expect((await screen.findAllByText("Voir les valeurs sous forme de tableau", { selector: "summary" })).length).toBe(2);
    const table = screen.getAllByRole("table", { hidden: true })[0];
    expect(within(table).getByRole("columnheader", { name: "Vues", hidden: true })).toBeInTheDocument();
    expect(within(table).getByText("07/12/2026")).toBeInTheDocument();
  });

  it("change de période via le sélecteur et la relit à 7 jours", async () => {
    const get = mockGet(() => contextStats());
    renderAt("/stats?days=90", <Stats />, "/stats");
    await screen.findByRole("region", { name: "Activité de votre visibilité" });
    expect(get).toHaveBeenCalledWith("stats/context/", { params: { days: 90 } });
    expect(screen.getByRole("radio", { name: "90 jours" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "7 jours" }));
    await waitFor(() => expect(get).toHaveBeenCalledWith("stats/context/", { params: { days: 7 } }));
  });

  it("contexte personnel : ni abonnés ni colonne d'abonnés", async () => {
    const data = contextStats({ followers_total: null });
    delete data.totals.new_followers;
    data.series = data.series.map(({ new_followers: _ignored, ...rest }) => rest);
    mockGet(() => data);
    renderAt("/stats", <Stats />, "/stats");
    await screen.findByRole("region", { name: "Activité de votre visibilité" });
    expect(screen.queryByText("Abonnés au total")).not.toBeInTheDocument();
    expect(screen.queryByText("Nouveaux abonnés")).not.toBeInTheDocument();
  });

  it("état vide pédagogique quand tout est à zéro, sans promotion diffusée", async () => {
    const zero = { views: cmp(0, 0), contacts: cmp(0, 0), shares: cmp(0, 0), favorites: cmp(0, 0), new_followers: cmp(0, 0) };
    mockGet(() =>
      contextStats({
        series: [{ date: "2026-12-07", views: 0, contacts: 0, shares: 0, favorites: 0, new_followers: 0 }],
        totals: zero,
        top_offers: [],
        sponsored: sponsored(0),
      }),
    );
    renderAt("/stats", <Stats />, "/stats");
    expect(await screen.findByText("Pas encore d'activité sur cette période")).toBeInTheDocument();
    expect(screen.getByText("Aucune promotion sur cette période")).toBeInTheDocument();
    expect(screen.getByText("Aucune offre n'a été vue sur cette période.")).toBeInTheDocument();
  });

  it("profil sans stats.view : état explicite, aucune requête", () => {
    state.capabilities = [];
    const get = mockGet(() => contextStats());
    renderAt("/stats", <Stats />, "/stats");
    expect(screen.getByText("Statistiques non disponibles pour ce profil")).toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
  });

  it("erreur 500 : « Réessayer » relit les statistiques", async () => {
    let call = 0;
    const get = mockGet((url) => {
      if (!url.startsWith("stats/")) return { min_count: 10, communes: [], cities: [], hidden_zones: 0 }; // provenance (L1-10), hors sujet ici
      call += 1;
      // une relance automatique (5xx) précède l'affichage de l'erreur
      return call <= 2 ? { response: { status: 500, data: {}, headers: {} } } : contextStats();
    });
    renderAt("/stats", <Stats />, "/stats");
    fireEvent.click(await screen.findByRole("button", { name: "Réessayer" }, { timeout: 3000 }));
    expect(await screen.findByRole("heading", { level: 1, name: /Fleuve/ })).toBeInTheDocument();
    expect(get.mock.calls.filter(([url]) => String(url).startsWith("stats/"))).toHaveLength(3);
  });

  it("403 DENY_PERMISSION : accès refusé", async () => {
    mockGet(() => ({ response: { status: 403, data: { code: "DENY_PERMISSION" }, headers: {} } }));
    renderAt("/stats", <Stats />, "/stats");
    expect(await screen.findByText("Statistiques non disponibles pour ce profil")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Réessayer" })).not.toBeInTheDocument();
  });
});

describe("export CSV", () => {
  beforeEach(() => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  });
  afterEach(() => vi.unstubAllGlobals());

  const open = async (exportAnswer: unknown, allowed = true) => {
    mockGet((url) => (url.endsWith("export/") ? exportAnswer : contextStats({ csv_export: { allowed } })));
    renderAt("/stats", <Stats />, "/stats");
    return screen.findByRole("button", { name: "Exporter en CSV" });
  };

  it("télécharge le fichier et le confirme", async () => {
    fireEvent.click(await open(new Blob(["x"])));
    expect(await screen.findByText("Le fichier CSV a été téléchargé.")).toBeInTheDocument();
  });

  it("429 : message de limite ; 403 plan_required : message de plan avec lien", async () => {
    fireEvent.click(await open({ response: { status: 429, data: {}, headers: {} } }));
    expect(await screen.findByText(/Trop d'exports/)).toBeInTheDocument();
  });

  it("403 plan_required", async () => {
    fireEvent.click(await open({ response: { status: 403, data: { code: "plan_required" }, headers: {} } }));
    expect(await screen.findByText(/pas inclus dans votre plan/)).toBeInTheDocument();
  });

  it("csv_export.allowed faux : bouton grisé avec explication", async () => {
    const button = await open(new Blob(["x"]), false);
    expect(button).toBeDisabled();
    expect(screen.getByText(/pas disponible avec votre plan/)).toBeInTheDocument();
  });
});

describe("statistiques d'une offre", () => {
  const offer: OfferStats = {
    scope: "offer",
    id: "o9",
    name: "Générateur 5 kVA",
    period,
    previous_period: prev,
    series: [{ date: "2026-12-07", views: 18, contacts: 1, shares: 1, favorites: 0 }],
    totals: { views: cmp(18, 9), contacts: cmp(1, 1), shares: cmp(1, 0), favorites: cmp(0, 0) },
    sponsored: sponsored(0),
    csv_export: { allowed: true },
  };

  it("affiche l'offre, propose de la promouvoir sans promotion, et 404 donne un état clair", async () => {
    mockGet(() => offer);
    renderAt("/stats/offers/o9", <OfferStatsPage />, "/stats/offers/:id");
    expect(await screen.findByRole("heading", { level: 1, name: /Générateur 5 kVA/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Promouvoir cette offre" })).toHaveAttribute("href", "/promote/offer/o9");
  });

  it("404 : statistiques introuvables", async () => {
    mockGet(() => ({ response: { status: 404, data: {}, headers: {} } }));
    renderAt("/stats/offers/zz", <OfferStatsPage />, "/stats/offers/:id");
    expect(await screen.findByText("Statistiques introuvables")).toBeInTheDocument();
  });
});

describe("statistiques d'une promotion", () => {
  const promo: PromotionStats = {
    scope: "promotion",
    id: "pr1",
    label: "Sponsorisé",
    status: "ACTIVE",
    target: { type: "OFFER", id: "o9", name: "Générateur 5 kVA" },
    starts_at: "2026-11-27T09:00:00Z",
    ends_at: "2026-12-27T09:00:00Z",
    period,
    previous_period: prev,
    series: [{ date: "2026-12-07", impressions: 40, clicks: 3 }],
    totals: { impressions: 300, clicks: 18, click_rate_percent: 6 },
    target_activity: { views: cmp(60, 30), contacts: cmp(4, 2), shares: cmp(1, 1), favorites: cmp(2, 0) },
    csv_export: { allowed: true },
  };

  it("affiche affichages, clics, taux de clic et la comparaison d'activité de la cible", async () => {
    mockGet(() => promo);
    renderAt("/stats/promotions/pr1", <PromotionStatsPage />, "/stats/promotions/:id");
    expect(await screen.findByText("Taux de clic")).toBeInTheDocument();
    expect(screen.getByText("6 %")).toBeInTheDocument();
    expect(screen.getByText("Activité de la cible pendant la promotion")).toBeInTheDocument();
    expect(screen.getByText(/ne prouvent pas que la promotion en est la cause/)).toBeInTheDocument();
  });

  it("promotion jamais démarrée : explication, aucun chiffre inventé", async () => {
    mockGet(() => ({ ...promo, status: "PENDING_PAYMENT", period: null, previous_period: null, series: [], target_activity: null, totals: { impressions: 0, clicks: 0, click_rate_percent: null } }));
    renderAt("/stats/promotions/pr1", <PromotionStatsPage />, "/stats/promotions/:id");
    expect(await screen.findByText("Cette promotion n'a pas encore diffusé")).toBeInTheDocument();
    expect(screen.queryByText("Taux de clic")).not.toBeInTheDocument();
  });
});

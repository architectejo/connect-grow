/**
 * Recette QA PERF-1b : la page d'accueil complète (sections réelles, cartes simplifiées) passe par `home/`,
 * conserve l'appel personnalisé des offres pour un visiteur connecté et retombe sur les anciens appels en panne.
 */
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { marketplaceKeys } from "@/hooks/use-marketplace";
import Index from "./Index";

const auth = vi.hoisted(() => ({ isAuthenticated: false, user: null }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock("@/components/common", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/common")>()),
  PostCard: ({ post }: { post: { title: string } }) => <p>{post.title}</p>,
}));
vi.mock("@/components/events/EventCardItem", () => ({ EventCardItem: ({ event }: { event: { title: string } }) => <p>{event.title}</p> }));
vi.mock("@/components/giving/CampaignCardItem", () => ({
  CampaignCardItem: ({ campaign }: { campaign: { title: string } }) => <p>{campaign.title}</p>,
}));
vi.mock("@/components/jobs/JobCard", () => ({ JobCard: ({ offer }: { offer: { title: string } }) => <li>{offer.title}</li> }));

const ok = (results: unknown[]) => ({ status: "ok", count: results.length, results });
const home = (over: Record<string, unknown> = {}) => ({
  generated_at: "2026-12-24T10:00:00+00:00",
  blocks: {
    categories: ok([{ id: "c1", name: "Mode", slug: "mode" }]),
    cities: ok([{ id: "v1", name: "Kinshasa", communes: [{ id: "m1", name: "Gombe" }] }]),
    posts: ok([{ id: "p1", title: "Offre agrégée", is_favorited: false }]),
    events: ok([{ id: "e1", title: "Concert agrégé" }]),
    campaigns: ok([{ id: "k1", title: "Campagne agrégée" }]),
    jobs: ok([{ id: "j1", title: "Emploi agrégé" }]),
    ...over,
  },
});
const page = (title: string) => ({ count: 1, next: null, previous: null, results: [{ id: title, title }] });
const legacy: Record<string, unknown> = {
  "marketplace/categories/": [{ id: "old-c", name: "Ancienne catégorie", slug: "old" }],
  "marketplace/cities/": [{ id: "old-v", name: "Ville", communes: [] }],
  "marketplace/posts/": [{ id: "old-p", title: "Offre personnelle", is_favorited: true }],
  "events/": page("Ancien concert"),
  "campaigns/": page("Ancienne campagne"),
  "jobs/offers/": page("Ancien emploi"),
};
const LEGACY_URLS = Object.keys(legacy);

function mockNetwork(homeResponse: () => Promise<unknown>) {
  return vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url === "home/") return homeResponse();
    if (url in legacy) return { data: legacy[url] };
    throw new Error(`appel inattendu : ${url}`);
  });
}
const urls = (spy: ReturnType<typeof mockNetwork>) => spy.mock.calls.map((call) => call[0]).sort();
const httpError = (status: number, headers: Record<string, string> = {}) => ({
  isAxiosError: true, response: { status, data: { detail: "x", code: "home_unavailable" }, headers },
});

function renderIndex() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Index />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  auth.isAuthenticated = false;
});
afterEach(() => vi.restoreAllMocks());

describe("PERF-1b recette : page d'accueil", () => {
  it("anonyme : un seul appel `home/` alimente toute la page", async () => {
    const get = mockNetwork(async () => ({ data: home() }));
    renderIndex();
    for (const title of ["Offre agrégée", "Concert agrégé", "Campagne agrégée", "Emploi agrégé"]) {
      expect(await screen.findByText(title)).toBeInTheDocument();
    }
    expect(urls(get)).toEqual(["home/"]);
  });

  it("connecté : `home/` sans `posts` et recommandations personnelles conservées (2 appels)", async () => {
    auth.isAuthenticated = true;
    const get = mockNetwork(async () => ({ data: home({ posts: undefined }) }));
    renderIndex();
    expect(await screen.findByText("Offre personnelle")).toBeInTheDocument();
    expect(await screen.findByText("Emploi agrégé")).toBeInTheDocument();
    expect(urls(get)).toEqual(["home/", "marketplace/posts/"]);
    const homeCall = get.mock.calls.find((call) => call[0] === "home/")!;
    expect(homeCall[1]).toEqual({ params: { blocks: "categories,cities,events,campaigns,jobs" } });
  });

  it("panne 503 de `home/` : repli sur les six anciens appels, page complète", async () => {
    const get = mockNetwork(async () => Promise.reject(httpError(503)));
    renderIndex();
    for (const title of ["Offre personnelle", "Ancien concert", "Ancienne campagne", "Ancien emploi"]) {
      expect(await screen.findByText(title)).toBeInTheDocument();
    }
    expect(urls(get)).toEqual(["home/", ...LEGACY_URLS].sort());
  });

  it("réponse 200 non conforme (page HTML servie à la place de l'API) : repli plutôt qu'une page vide", async () => {
    const get = mockNetwork(async () => ({ data: "<!doctype html><html></html>" }));
    renderIndex();
    expect(await screen.findByText("Ancien concert")).toBeInTheDocument();
    expect(urls(get)).toEqual(["home/", ...LEGACY_URLS].sort());
  });

  it("anonyme, bloc `posts` en erreur : seul l'ancien appel des offres part", async () => {
    const get = mockNetwork(async () => ({ data: home({ posts: { status: "error", count: 0, results: [], code: "block_unavailable" } }) }));
    renderIndex();
    expect(await screen.findByText("Offre personnelle")).toBeInTheDocument();
    expect(screen.getByText("Concert agrégé")).toBeInTheDocument();
    expect(urls(get)).toEqual(["home/", "marketplace/posts/"]);
  });

  it("429 anonyme : aucun repli, message d'attente en français", async () => {
    const get = mockNetwork(async () => Promise.reject(httpError(429, { "retry-after": "60" })));
    renderIndex();
    expect(await screen.findByRole("button", { name: /réessayer/i })).toBeInTheDocument();
    expect(screen.getByText("Trop de tentatives, réessayez dans 60 secondes.")).toBeInTheDocument();
    expect(urls(get)).toEqual(["home/"]);
  });

  it("connecté + 429 : l'appel personnel `marketplace/posts/` part et ses données sont en cache (précondition de A1)", async () => {
    auth.isAuthenticated = true;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const get = mockNetwork(async () => Promise.reject(httpError(429, { "retry-after": "60" })));
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Index />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(urls(get)).toEqual(["home/", "marketplace/posts/"]));
    const personal = marketplaceKeys.posts({ ordering: "-visibility_score", page_size: 8 }, 8);
    await waitFor(() => expect(client.getQueryData(personal)).toEqual(legacy["marketplace/posts/"]));
  });

  // Anomalie QA PERF-1b-A1 (corrigée) : pour un visiteur connecté, les recommandations ne dépendent pas de `home/`
  // (appel personnel `marketplace/posts/`) ; un 429 ou un 400 de `home/` ne doit pas les remplacer par un état d'erreur.
  it.each([429, 400])("connecté + %i sur `home/` : les recommandations personnelles restent affichées", async (status) => {
    auth.isAuthenticated = true;
    const get = mockNetwork(async () => Promise.reject(httpError(status, { "retry-after": "60" })));
    renderIndex();
    expect(await screen.findByText("Offre personnelle", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /réessayer/i })).not.toBeInTheDocument();
    // Les autres blocs ne se replient pas : leurs sections restent masquées, aucun ancien appel ne part.
    expect(screen.queryByText("Ancien concert")).not.toBeInTheDocument();
    expect(urls(get)).toEqual(["home/", "marketplace/posts/"]);
  });
});

describe("PERF-1b recette : clés partagées", () => {
  it("un bloc `categories` en erreur n'écrit rien dans la clé partagée ; l'ancien appel la remplit", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const get = mockNetwork(async () => ({ data: home({ categories: { status: "error", count: 0, results: [], code: "block_unavailable" } }) }));
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <Index />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(client.getQueryData(["marketplace", "categories"])).toEqual(legacy["marketplace/categories/"]));
    expect(client.getQueryData(["marketplace", "cities"])).toEqual(home().blocks.cities.results);
    expect(urls(get)).toEqual(["home/", "marketplace/categories/"]);
  });
});

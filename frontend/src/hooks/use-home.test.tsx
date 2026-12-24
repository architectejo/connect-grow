import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { HomeBlockName } from "@/api/types";
import { isFallbackError, useHomeBlock } from "./use-home";

const auth = vi.hoisted(() => ({ isAuthenticated: false }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));

const ok = (results: unknown[]) => ({ status: "ok", count: results.length, results });
const broken = { status: "error", count: 0, results: [], code: "block_unavailable" };
const homeBody = (over: Record<string, unknown> = {}) => ({
  generated_at: "2026-12-23T10:00:00Z",
  blocks: {
    categories: ok([{ id: "c1", name: "Mode" }]),
    cities: ok([{ id: "v1", name: "Kinshasa", communes: [] }]),
    posts: ok([{ id: "p1", is_favorited: false }]),
    events: ok([{ id: "e1" }]),
    campaigns: ok([{ id: "k1" }]),
    jobs: ok([{ id: "j1" }]),
    ...over,
  },
});
const httpError = (status: number) => ({ isAxiosError: true, response: { status, data: { detail: "x", code: "home_unavailable" }, headers: {} } });
const networkError = { isAxiosError: true };

const page = (id: string) => ({ count: 1, next: null, previous: null, results: [{ id }] });
const legacyBodies: Record<string, unknown> = {
  "marketplace/categories/": [{ id: "old-c" }],
  "marketplace/cities/": [{ id: "old-v", name: "V", communes: [] }],
  "marketplace/posts/": [{ id: "old-p" }],
  "events/": page("old-e"),
  "campaigns/": page("old-k"),
  "jobs/offers/": page("old-j"),
};

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

const useAll = () => {
  const names: HomeBlockName[] = ["categories", "cities", "posts", "events", "campaigns", "jobs"];
  return {
    categories: useHomeBlock("categories"),
    cities: useHomeBlock("cities"),
    posts: useHomeBlock("posts"),
    events: useHomeBlock("events"),
    campaigns: useHomeBlock("campaigns"),
    jobs: useHomeBlock("jobs"),
    names,
  };
};

/** Simule le réseau : `home` décide de la réponse de `home/`, les anciens points d'accès répondent normalement. */
function mockNetwork(home: () => Promise<unknown>) {
  return vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url === "home/") return home();
    return { data: legacyBodies[url] };
  });
}
const urls = (spy: ReturnType<typeof mockNetwork>) => spy.mock.calls.map((call) => call[0]);

beforeEach(() => {
  auth.isAuthenticated = false;
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(() => vi.restoreAllMocks());

describe("isFallbackError", () => {
  it("autorise le repli sur réseau, 404 et 5xx seulement", () => {
    expect([networkError, httpError(404), httpError(500), httpError(503)].map(isFallbackError)).toEqual([true, true, true, true]);
    expect([httpError(429), httpError(400)].map(isFallbackError)).toEqual([false, false]);
  });
});

describe("accueil agrégé", () => {
  it("visiteur anonyme : un seul appel réseau alimente les six blocs et les clés partagées", async () => {
    const get = mockNetwork(async () => ({ data: homeBody() }));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.jobs.items).toHaveLength(1));
    expect(result.current.categories.items[0].id).toBe("c1");
    expect(result.current.posts.items[0].id).toBe("p1");
    expect(result.current.events.items[0].id).toBe("e1");
    expect(result.current.campaigns.items[0].id).toBe("k1");
    expect(urls(get)).toEqual(["home/"]);
    expect(get.mock.calls[0][1]).toEqual({ params: { blocks: "categories,cities,posts,events,campaigns,jobs" } });
    expect(client.getQueryData(["marketplace", "categories"])).toEqual([{ id: "c1", name: "Mode" }]);
    expect(client.getQueryData(["marketplace", "cities"])).toBeDefined();
  });

  it("pendant le chargement : squelettes, pas de contenu vide", () => {
    mockNetwork(() => new Promise(() => {}));
    const { result } = renderHook(useAll, { wrapper });
    expect(result.current.events.isLoading).toBe(true);
    expect(result.current.posts.isLoading).toBe(true);
  });

  it("visiteur connecté : home/ sans posts, plus marketplace/posts/ avec page_size 8 (2 appels)", async () => {
    auth.isAuthenticated = true;
    const get = mockNetwork(async () => ({ data: homeBody({ posts: undefined }) }));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.posts.items).toHaveLength(1));
    await waitFor(() => expect(result.current.jobs.items).toHaveLength(1));
    expect(urls(get).sort()).toEqual(["home/", "marketplace/posts/"]);
    const homeCall = get.mock.calls.find((call) => call[0] === "home/")!;
    expect(homeCall[1]).toEqual({ params: { blocks: "categories,cities,events,campaigns,jobs" } });
    const postsCall = get.mock.calls.find((call) => call[0] === "marketplace/posts/")!;
    expect(postsCall[1]).toEqual({ params: { ordering: "-visibility_score", page_size: 8 } });
    expect(result.current.posts.items[0].id).toBe("old-p");
  });

  it("un bloc en erreur : repli sur ce bloc seulement", async () => {
    const get = mockNetwork(async () => ({ data: homeBody({ events: broken }) }));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.events.items).toHaveLength(1));
    expect(result.current.events.items[0].id).toBe("old-e");
    expect(result.current.jobs.items[0].id).toBe("j1");
    expect(urls(get).sort()).toEqual(["events/", "home/"]);
  });

  it.each([404, 503, 500])("repli sur les six anciens appels après un %i", async (status) => {
    const get = mockNetwork(async () => Promise.reject(httpError(status)));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.jobs.items).toHaveLength(1));
    expect(result.current.categories.items[0].id).toBe("old-c");
    expect(result.current.posts.items[0].id).toBe("old-p");
    expect(result.current.campaigns.items[0].id).toBe("old-k");
    expect(urls(get).sort()).toEqual(["campaigns/", "events/", "home/", "jobs/offers/", "marketplace/categories/", "marketplace/cities/", "marketplace/posts/"]);
  });

  it("repli après une erreur réseau", async () => {
    mockNetwork(async () => Promise.reject(networkError));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.events.items).toHaveLength(1));
  });

  it("429 : aucun repli, message d'attente, un seul appel", async () => {
    const get = mockNetwork(async () => Promise.reject({ isAxiosError: true, response: { status: 429, data: {}, headers: { "retry-after": "12" } } }));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.events.isError).toBe(true));
    expect(result.current.events.errorMessage).toMatch(/12/);
    expect(result.current.posts.isError).toBe(true);
    expect(urls(get)).toEqual(["home/"]);
  });

  it("400 : aucun repli", async () => {
    const get = mockNetwork(async () => Promise.reject(httpError(400)));
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.events.isError).toBe(true));
    expect(urls(get)).toEqual(["home/"]);
  });

  // Anomalie QA PERF-1b-A1 : les offres d'un visiteur connecté viennent de l'appel personnel, pas de `home/`.
  it.each([429, 400])("connecté + %i sur home/ : offres personnelles affichées, autres blocs bloqués sans repli", async (status) => {
    auth.isAuthenticated = true;
    const get = mockNetwork(async () =>
      Promise.reject({ isAxiosError: true, response: { status, data: { detail: "x" }, headers: { "retry-after": "12" } } }),
    );
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.posts.items).toHaveLength(1));
    expect(result.current.posts.items[0].id).toBe("old-p");
    expect(result.current.posts.isError).toBe(false);
    expect(result.current.posts.errorMessage).toBeUndefined();
    for (const name of ["categories", "cities", "events", "campaigns", "jobs"] as const) {
      expect(result.current[name].isError).toBe(true);
      expect(result.current[name].items).toEqual([]);
    }
    if (status === 429) expect(result.current.events.errorMessage).toMatch(/12/);
    expect(urls(get).sort()).toEqual(["home/", "marketplace/posts/"]);
  });

  it("repli : campagnes et emplois suivent la règle des anciens hooks (une nouvelle tentative sur 5xx, aucune sur 4xx)", async () => {
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url === "home/" || url === "campaigns/") throw httpError(503);
      if (url === "jobs/offers/") throw httpError(429);
      return { data: legacyBodies[url] };
    });
    const { result } = renderHook(useAll, { wrapper });
    await waitFor(() => expect(result.current.campaigns.isError).toBe(true), { timeout: 5000 });
    expect(result.current.jobs.isError).toBe(true);
    const calls = urls(get);
    expect(calls.filter((url) => url === "campaigns/")).toHaveLength(2);
    expect(calls.filter((url) => url === "jobs/offers/")).toHaveLength(1);
  });
});

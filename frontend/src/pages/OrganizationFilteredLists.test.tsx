import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Campaigns from "./Campaigns";
import Events from "./Events";
import Jobs from "./Jobs";
import Tenders from "./Tenders";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: null, isAuthenticated: false }) }));

const ORG = "11111111-2222-4333-8444-555555555555";
let failing = false;
const calls: { url: string; params?: Record<string, unknown> }[] = [];

beforeAll(() => {
  configure({ asyncUtilTimeout: 5000 });
});
vi.setConfig({ testTimeout: 20_000 });

beforeEach(() => {
  failing = false;
  calls.length = 0;
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string, config?: { params?: Record<string, unknown> }) => {
    calls.push({ url, params: config?.params });
    if (url.startsWith("pages/organizations/")) return { data: { display_name: "Atelier Tech Kinshasa" } };
    if (url.includes("cities") || url.includes("categories")) return { data: [] };
    if (failing) throw new Error("réseau");
    return { data: { count: 0, next: null, previous: null, results: [] } };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

function Where() {
  const { search } = useLocation();
  return <output data-testid="search">{search}</output>;
}

const renderPage = (page: ReactNode, search = "") =>
  render(
    <MemoryRouter initialEntries={[`/liste${search}`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        {page}
        <Where />
      </QueryClientProvider>
    </MemoryRouter>,
  );

const PAGES = [
  { name: "Événements", page: <Events />, empty: "Aucun événement ne correspond" },
  { name: "Campagnes", page: <Campaigns />, empty: "Aucune campagne en cours" },
  { name: "Emplois", page: <Jobs />, empty: "Aucune offre d'emploi pour le moment" },
  { name: "Appels d'offres", page: <Tenders />, empty: "Aucun appel d'offres pour le moment" },
];

describe.each(PAGES)("$name : filtre ?organization=", ({ page, empty }) => {
  it("sans filtre : pas de bandeau, état vide", async () => {
    renderPage(page);
    expect(await screen.findByText(empty)).toBeInTheDocument();
    expect(screen.queryByText(/Filtré sur/)).not.toBeInTheDocument();
  });

  it("filtre valide : bandeau nommé, filtre envoyé, retrait du filtre", async () => {
    renderPage(page, `?organization=${ORG}`);
    expect(await screen.findByText("Filtré sur : Atelier Tech Kinshasa")).toBeInTheDocument();
    await screen.findByText(empty);
    expect(calls.some((c) => c.params?.organization === ORG)).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Retirer le filtre" }));
    expect(screen.queryByText(/Filtré sur/)).not.toBeInTheDocument();
    expect(screen.getByTestId("search")).toHaveTextContent("");
  });

  it("valeur invalide : message dédié, pas de recherche du nom", async () => {
    renderPage(page, "?organization=pas-un-uuid");
    expect(await screen.findByText("Ce filtre d'organisation n'est pas valide.")).toBeInTheDocument();
    expect(calls.some((c) => c.url.startsWith("pages/organizations/"))).toBe(false);
  });

  it("erreur serveur : bouton Réessayer", async () => {
    failing = true;
    renderPage(page);
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });
});

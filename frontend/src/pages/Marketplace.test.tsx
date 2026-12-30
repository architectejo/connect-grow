import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import identity from "@/api/__fixtures__/backend-identity.json";
import Marketplace from "./Marketplace";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: null, isAuthenticated: false }) }));
vi.mock("@/hooks/use-features", () => ({ useFeatures: () => ({ exchangeEnabled: false }) }));
vi.mock("react-intersection-observer", () => ({ useInView: () => ({ ref: () => {}, inView: false }) }));

const offer = { ...identity.post_detail_organization, id: "p1", title: "Plomberie sur mesure", price: null, is_quote_only: true };
const searches: Record<string, unknown>[] = [];
let respond: (params: Record<string, unknown>) => unknown;
let sponsored: unknown;

beforeEach(() => {
  searches.length = 0;
  sponsored = [];
  respond = () => ({ count: 1, next: null, previous: null, results: [offer] });
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string, config?: { params?: Record<string, unknown> }) => {
    if (url === "promotions/sponsored/") return { data: sponsored };
    if (url !== "marketplace/posts/") return { data: [] };
    searches.push(config?.params ?? {});
    return { data: respond(config?.params ?? {}) };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

let location = "";
let back: () => void;
function Probe() {
  location = useLocation().search;
  const navigate = useNavigate();
  back = () => navigate(-1);
  return null;
}

const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Marketplace />
        <Probe />
      </QueryClientProvider>
    </MemoryRouter>,
  );

// Machine de développement lente : délais propres à ce fichier, indépendants de la configuration
vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

describe("Recherche de la marketplace", () => {
  it("lit les filtres de l'URL, demande une page et affiche « Sur devis » avec le type de vendeur", async () => {
    renderAt("/marketplace?seller_type=ORGANIZATION&org_type=ONG&min_rating=4&sort=price_asc");
    expect(await screen.findByText("Plomberie sur mesure")).toBeInTheDocument();
    expect(searches[0]).toMatchObject({ page: 1, seller_type: "ORGANIZATION", org_type: "ONG", min_rating: "4", sort: "price_asc" });
    expect(screen.getByText("Sur devis", { selector: "span.font-display" })).toBeInTheDocument();
    expect(screen.getByText("Entreprise", { selector: "span.truncate" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retirer le filtre ONG" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retirer le filtre Note 4 et plus" })).toBeInTheDocument();
  });

  it("un ancien lien `ordering=` reste compris", async () => {
    renderAt("/marketplace?ordering=-created_at");
    await screen.findByText("Plomberie sur mesure");
    expect(searches[0]).toMatchObject({ sort: "recent" });
    expect(searches[0]).not.toHaveProperty("ordering");
  });

  it("un choix de filtre met l'URL à jour et le retour arrière le défait", async () => {
    renderAt("/marketplace");
    await screen.findByText("Plomberie sur mesure");
    fireEvent.click(screen.getByRole("button", { name: "Prestataire" }));
    await waitFor(() => expect(location).toBe("?seller_type=PROVIDER"));
    await waitFor(() => expect(searches.at(-1)).toMatchObject({ seller_type: "PROVIDER" }));
    back();
    await waitFor(() => expect(location).toBe(""));
  });

  it("la saisie est différée : une seule recherche, avec le dernier texte", async () => {
    renderAt("/marketplace");
    await screen.findByText("Plomberie sur mesure");
    const input = screen.getByRole("textbox", { name: "Rechercher" });
    fireEvent.change(input, { target: { value: "plo" } });
    fireEvent.change(input, { target: { value: "plombier" } });
    expect(location).toBe("");
    await waitFor(() => expect(location).toBe("?search=plombier"));
    await waitFor(() => expect(searches.at(-1)).toMatchObject({ search: "plombier" }));
    expect(searches.some((params) => params.search === "plo")).toBe(false);
  });

  it("une fourchette de prix est envoyée avec une devise", async () => {
    renderAt("/marketplace");
    await screen.findByText("Plomberie sur mesure");
    const min = screen.getByRole("spinbutton", { name: "Prix minimum" });
    fireEvent.change(min, { target: { value: "10" } });
    fireEvent.blur(min);
    await waitFor(() => expect(searches.at(-1)).toMatchObject({ price_min: "10", currency: "USD" }));
  });

  it("filtre refusé (400) : message en français et réinitialisation", async () => {
    respond = (params) => {
      if (params.price_min) throw { response: { status: 400, data: { code: "invalid_price_range", detail: "x", field: "price_min" } } };
      return { count: 1, next: null, previous: null, results: [offer] };
    };
    renderAt("/marketplace?price_min=50&price_max=10&currency=USD");
    expect(await screen.findByRole("alert")).toHaveTextContent("Le prix minimum dépasse le prix maximum.");
    fireEvent.click(screen.getAllByRole("button", { name: "Réinitialiser" }).at(-1)!);
    expect(await screen.findByText("Plomberie sur mesure")).toBeInTheDocument();
    expect(location).toBe("");
  });

  it("aucun résultat : état vide avec élargissement de la recherche", async () => {
    respond = () => ({ count: 0, next: null, previous: null, results: [] });
    renderAt("/marketplace?quote_only=true");
    expect(await screen.findByText("Aucune annonce ne correspond")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Élargir la recherche" })).toBeInTheDocument();
  });

  it("liste courte : l'emplacement « Sponsorisé » attend la dernière page", async () => {
    sponsored = {
      label: "Sponsorisé",
      every_n: 5,
      results: [{ sponsored: true, label: "Sponsorisé", promotion_id: "m1", target_type: "OFFER", target_id: "x9", title: "Offre payée", image_url: null }],
    };
    respond = (params) =>
      params.page === 1
        ? { count: 2, next: "page2", previous: null, results: [offer] }
        : { count: 2, next: null, previous: "page1", results: [{ ...offer, id: "p2", title: "Deuxième page" }] };
    renderAt("/marketplace");
    const more = await screen.findByRole("button", { name: "Voir plus d'annonces" });
    await waitFor(() => expect(vi.mocked(apiClient.get).mock.calls.some(([url]) => url === "promotions/sponsored/")).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByRole("article", { name: "Sponsorisé : Offre payée" })).not.toBeInTheDocument();
    fireEvent.click(more);
    expect(await screen.findByRole("article", { name: "Sponsorisé : Offre payée" })).toBeInTheDocument();
  });

  it("« Voir plus » charge la page suivante", async () => {
    respond = (params) =>
      params.page === 1
        ? { count: 13, next: "page2", previous: null, results: [offer] }
        : { count: 13, next: null, previous: "page1", results: [{ ...offer, id: "p2", title: "Deuxième page" }] };
    renderAt("/marketplace");
    fireEvent.click(await screen.findByRole("button", { name: "Voir plus d'annonces" }));
    expect(await screen.findByText("Deuxième page")).toBeInTheDocument();
    expect(searches.at(-1)).toMatchObject({ page: 2 });
  });
});

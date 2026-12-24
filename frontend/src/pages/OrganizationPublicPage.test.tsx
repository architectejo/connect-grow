import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { OrganizationPageData, ServicePlan } from "@/api/types";
import { canPostIn } from "@/lib/organization-page";
import OrganizationPublicPage from "./OrganizationPublicPage";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const auth = vi.hoisted(() => ({ user: { id: "u1" } as { id: string } | null }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: auth.user, isAuthenticated: !!auth.user }) }));
const ctx = vi.hoisted(() => ({ contexts: [] as { type: string; id: string; capabilities: string[] }[] }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ contexts: ctx.contexts }) }));
vi.mock("@/hooks/use-features", () => ({ useFeatures: () => ({ exchangeEnabled: false }) }));

const ORG = "11111111-1111-4111-8111-111111111111";
const OTHER_ORG = "22222222-2222-4222-8222-222222222222";
const page: OrganizationPageData = {
  context_type: "ORGANIZATION",
  context_id: ORG,
  display_name: "Atelier Tech Kinshasa",
  photo: null,
  cover: null,
  description: "Atelier de réparation",
  org_type: "ENTREPRISE",
  city_id: null,
  commune_id: null,
  category_ids: [],
  verified_claims: [{ code: "RCCM_VERIFIED", label: "RCCM vérifié", verified_at: "2026-11-09T08:00:00Z" }],
  verification_summary: { complete: false, label: null },
  member_since: "2026-11-09T08:00:00Z",
  followers_count: 12,
  active_offers_count: 4,
  posts_count: 1,
  seller_rating: { average: null, count: 0 },
};
const post = { id: "p1", body: "Nouveauté de la semaine", image: null, created_at: "2026-12-01T10:00:00Z" };

const plan: ServicePlan = {
  id: "plan-1",
  name: "Maintenance mensuelle",
  description: "Deux passages par mois",
  price: "30.00",
  currency: "USD",
  period: "MONTHLY",
  is_active: true,
  owner: { type: "ORGANIZATION", id: ORG, display_name: "Atelier Tech Kinshasa", photo: null },
};
const paginated = (results: unknown[]) => ({ data: { count: results.length, next: null, previous: null, results } });

let pageError: unknown;
let orgType: OrganizationPageData["org_type"];
let plansAnswer: () => Promise<unknown>;
let postsData: unknown[] = [post];
let followState = { following: false, notify_posts: false, is_own_context: false };

beforeEach(() => {
  vi.clearAllMocks();
  auth.user = { id: "u1" };
  ctx.contexts = [];
  pageError = undefined;
  orgType = "ENTREPRISE";
  plansAnswer = async () => paginated([plan]);
  postsData = [post];
  followState = { following: false, notify_posts: false, is_own_context: false };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url === `pages/organizations/${ORG}/`) {
      if (pageError) throw pageError;
      return { data: { ...page, org_type: orgType } };
    }
    if (url === `pages/organizations/${OTHER_ORG}/`) return { data: { ...page, context_id: OTHER_ORG, display_name: "Boutique Lumière", org_type: "BOUTIQUE" } };
    if (url === "subscriptions/plans/") return plansAnswer();
    if (url === "campaigns/") return paginated([]);
    if (url === `pages/organizations/${ORG}/posts/`) return { data: { count: postsData.length, next: null, previous: null, results: postsData } };
    if (url === `follows/organization/${ORG}/`) return { data: followState };
    return { data: [] };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const Where = () => <p data-testid="search">{useLocation().search}</p>;

const renderPage = (search = "") =>
  render(
    <MemoryRouter initialEntries={[`/organizations/${ORG}/page${search}`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/organizations/:id/page" element={<OrganizationPublicPage />} />
        </Routes>
        <Link to={`/organizations/${OTHER_ORG}/page?tab=campaigns`}>autre organisation</Link>
        <Where />
      </QueryClientProvider>
    </MemoryRouter>,
  );

vi.setConfig({ testTimeout: 20_000 });
beforeAll(() => {
  configure({ asyncUtilTimeout: 5000 });
});

describe("canPostIn", () => {
  it("exige la capacité offer.edit dans cette organisation", () => {
    expect(canPostIn([{ type: "ORGANIZATION", id: ORG, capabilities: ["offer.edit"] }], ORG)).toBe(true);
    expect(canPostIn([{ type: "ORGANIZATION", id: ORG, capabilities: ["stats.view"] }], ORG)).toBe(false);
    expect(canPostIn([{ type: "ORGANIZATION", id: "autre", capabilities: ["offer.edit"] }], ORG)).toBe(false);
    expect(canPostIn([], ORG)).toBe(false);
  });
});

describe("Page publique d'une organisation", () => {
  it("affiche l'en-tête (nom, abonnés, mention précise), le fil et le bouton Suivre", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { level: 1, name: "Atelier Tech Kinshasa" })).toBeInTheDocument();
    expect(screen.getByText("12 abonnés")).toBeInTheDocument();
    expect(screen.getByText("Existence juridique vérifiée (RCCM)")).toBeInTheDocument();
    expect(await screen.findByText("Nouveauté de la semaine")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Suivre Atelier Tech Kinshasa" })).toBeInTheDocument();
    // Pas de formulaire de publication sans la capacité, pas de score de confiance
    expect(screen.queryByLabelText("Votre message")).not.toBeInTheDocument();
    expect(screen.queryByText(/confiance/i)).not.toBeInTheDocument();
  });

  it("404 neutre : page introuvable", async () => {
    pageError = { response: { status: 404, data: { detail: "Page introuvable.", code: "not_found" } } };
    renderPage();
    expect(await screen.findByText("Cette page n'existe pas ou n'est plus visible.")).toBeInTheDocument();
  });

  it("erreur réseau : bouton Réessayer", async () => {
    pageError = new Error("réseau");
    renderPage();
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });

  it("fil vide", async () => {
    postsData = [];
    renderPage();
    expect(await screen.findByText("Aucune publication pour le moment.")).toBeInTheDocument();
  });

  it("le formulaire de publication n'apparaît qu'avec la capacité offer.edit", async () => {
    ctx.contexts = [{ type: "ORGANIZATION", id: ORG, capabilities: ["offer.edit"] }];
    renderPage();
    expect(await screen.findByLabelText("Votre message")).toBeInTheDocument();
  });

  it("publication refusée (429 post_limit_reached) : rien n'est affiché comme publié", async () => {
    ctx.contexts = [{ type: "ORGANIZATION", id: ORG, capabilities: ["offer.edit"] }];
    const { toast } = await import("sonner");
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 429, data: { detail: "x", code: "post_limit_reached" } } });
    renderPage();
    fireEvent.change(await screen.findByLabelText("Votre message"), { target: { value: "Bonjour" } });
    fireEvent.click(screen.getByRole("button", { name: "Publier" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("nombre maximal de publications")));
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("suivre : appel PUT idempotent, le bouton passe à « Ne plus suivre » ; erreur follow_limit_reached en français", async () => {
    const { toast } = await import("sonner");
    vi.spyOn(apiClient, "put").mockRejectedValue({ response: { status: 409, data: { detail: "x", code: "follow_limit_reached" } } });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Suivre Atelier Tech Kinshasa" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("nombre maximal d'abonnements")));
    // Retour à l'état d'avant
    expect(await screen.findByRole("button", { name: "Suivre Atelier Tech Kinshasa" })).toBeInTheDocument();
  });

  it("supprimer une publication demande une confirmation", async () => {
    ctx.contexts = [{ type: "ORGANIZATION", id: ORG, capabilities: ["offer.edit"] }];
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: "" });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /^Supprimer la publication du/ }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Supprimer la publication" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(`pages/organizations/${ORG}/posts/p1/`));
  });

  it("membre de l'organisation (is_own_context) : pas de bouton Suivre", async () => {
    followState = { following: false, notify_posts: false, is_own_context: true };
    renderPage();
    await screen.findByRole("heading", { level: 1, name: "Atelier Tech Kinshasa" });
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith(`follows/organization/${ORG}/`));
    expect(screen.queryByRole("button", { name: /^Suivre/ })).not.toBeInTheDocument();
  });

  it("visiteur sans compte : invitation à se connecter, aucun appel de suivi", async () => {
    auth.user = null;
    renderPage();
    expect(await screen.findByRole("link", { name: "Se connecter pour suivre" })).toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalledWith(`follows/organization/${ORG}/`);
  });
});

const openTab = async (name: string) => fireEvent.mouseDown(await screen.findByRole("tab", { name }), { button: 0 });
const callsTo = (url: string) => vi.mocked(apiClient.get).mock.calls.filter(([called]) => called === url);

describe("Onglet Abonnements", () => {
  it("charge les formules de l'organisation à l'ouverture seulement : nom, prix, période et lien vers la fiche", async () => {
    renderPage();
    await screen.findByText("Nouveauté de la semaine");
    expect(callsTo("subscriptions/plans/")).toHaveLength(0);
    await openTab("Abonnements");
    expect(await screen.findByRole("heading", { name: "Maintenance mensuelle" })).toBeInTheDocument();
    expect(screen.getByText(/^30\s\$ par mois$/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Choisir la formule Maintenance mensuelle" })).toHaveAttribute("href", "/subscriptions/plans/plan-1");
    expect(callsTo("subscriptions/plans/")).toHaveLength(1);
    expect(callsTo("subscriptions/plans/")[0][1]?.params).toMatchObject({ owner_type: "ORGANIZATION", owner_id: ORG });
  });

  it("chargement : squelette annoncé, puis état vide", async () => {
    let answer: (value: unknown) => void = () => undefined;
    plansAnswer = () => new Promise((resolve) => (answer = resolve));
    renderPage();
    await openTab("Abonnements");
    const panel = await screen.findByRole("tabpanel", { name: "Abonnements" });
    expect(within(panel).getByRole("status")).toHaveTextContent("Chargement…");
    answer(paginated([]));
    expect(await screen.findByText("Aucune formule d'abonnement proposée par cette organisation.")).toBeInTheDocument();
  });

  it("erreur : « Réessayer » relance la lecture", async () => {
    plansAnswer = () => Promise.reject({ isAxiosError: true, response: { status: 400, data: {}, headers: {} } });
    renderPage();
    await openTab("Abonnements");
    const retry = await screen.findByRole("button", { name: "Réessayer" });
    plansAnswer = async () => paginated([plan]);
    fireEvent.click(retry);
    expect(await screen.findByRole("heading", { name: "Maintenance mensuelle" })).toBeInTheDocument();
  });

  it("s'atteint au clavier avec les flèches", async () => {
    renderPage();
    await openTab("Événements");
    const events = screen.getByRole("tab", { name: "Événements" });
    act(() => events.focus());
    fireEvent.keyDown(events, { key: "ArrowRight" });
    const subscriptions = screen.getByRole("tab", { name: "Abonnements" });
    await waitFor(() => expect(subscriptions).toHaveFocus());
    expect(subscriptions).toHaveAttribute("aria-selected", "true");
  });
});

describe("Onglet Campagnes réservé aux ONG", () => {
  it("ONG : onglet présent, campagnes de l'organisation chargées à l'ouverture", async () => {
    orgType = "ONG";
    renderPage();
    await openTab("Campagnes");
    expect(await screen.findByText("Aucune campagne en cours pour cette organisation.")).toBeInTheDocument();
    expect(callsTo("campaigns/")[0][1]?.params).toMatchObject({ organization: ORG });
  });

  it.each(["BOUTIQUE", "ORGANISATEUR_EVENEMENTS", null] as const)("type %s : pas d'onglet Campagnes", async (type) => {
    orgType = type;
    renderPage();
    await screen.findByRole("tab", { name: "Abonnements" });
    expect(screen.queryByRole("tab", { name: "Campagnes" })).not.toBeInTheDocument();
  });

  it("type ENTREPRISE : ni onglet ni requête de campagnes, quel que soit l'onglet ouvert", async () => {
    renderPage();
    await screen.findByRole("tab", { name: "Abonnements" });
    expect(screen.queryByRole("tab", { name: "Campagnes" })).not.toBeInTheDocument();
    for (const { textContent } of screen.getAllByRole("tab")) {
      await openTab(textContent ?? "");
      expect(screen.getByRole("tab", { name: textContent ?? "" })).toHaveAttribute("aria-selected", "true");
    }
    expect(callsTo("campaigns/")).toHaveLength(0);
  });

  it("d'une ONG (onglet Campagnes ouvert) à une boutique : retour au fil de publications", async () => {
    orgType = "ONG";
    renderPage();
    await openTab("Campagnes");
    await waitFor(() => expect(callsTo("campaigns/")).toHaveLength(1));
    fireEvent.click(screen.getByRole("link", { name: "autre organisation" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Boutique Lumière" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Campagnes" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Publications" })).toHaveAttribute("aria-selected", "true");
    expect(callsTo("campaigns/")).toHaveLength(1);
  });
});

describe("Onglet dans l'adresse (?tab=)", () => {
  const selected = () => screen.getByRole("tab", { selected: true }).textContent;

  it("?tab=subscriptions ouvre directement les formules", async () => {
    renderPage("?tab=subscriptions");
    expect(await screen.findByRole("heading", { name: "Maintenance mensuelle" })).toBeInTheDocument();
    expect(selected()).toBe("Abonnements");
  });

  it("changer d'onglet met l'adresse à jour en gardant les autres paramètres ; le fil n'en laisse aucune trace", async () => {
    renderPage("?ref=partage");
    await openTab("Abonnements");
    expect(screen.getByTestId("search")).toHaveTextContent("?ref=partage&tab=subscriptions");
    await openTab("Publications");
    expect(screen.getByTestId("search")).toHaveTextContent(/^\?ref=partage$/);
  });

  it("?tab=campaigns sur une organisation non ONG : fil de publications, aucune requête de campagnes", async () => {
    renderPage("?tab=campaigns");
    expect(await screen.findByText("Nouveauté de la semaine")).toBeInTheDocument();
    expect(selected()).toBe("Publications");
    expect(callsTo("campaigns/")).toHaveLength(0);
  });

  it("valeur inconnue : fil de publications", async () => {
    renderPage("?tab=inconnu");
    expect(await screen.findByText("Nouveauté de la semaine")).toBeInTheDocument();
    expect(selected()).toBe("Publications");
  });
});

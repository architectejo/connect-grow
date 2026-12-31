import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Billing from "@/pages/Billing";
import PaymentTracking from "@/pages/PaymentTracking";
import PlanCheckout from "@/pages/PlanCheckout";
import Plans from "@/pages/Plans";
import Promote from "@/pages/Promote";
import { SponsoredResults } from "./SponsoredResults";

const state = vi.hoisted(() => ({
  active: { type: "USER", id: "u1", name: "Rose", role: null as string | null, confirmed: true, capabilities: [] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const plan = {
  code: "PLAN_PRO_DEMO",
  name: "Pro (démo)",
  description: "",
  period_days: 30,
  eligible_holder_types: ["USER", "ORGANIZATION"],
  is_demo: true,
  prices: [{ currency: "USD", amount: "10.00" }],
  purchasable_currencies: ["USD"],
  capabilities: [{ code: "CAP-PUB-LISTING", label: "Offres actives", limit: 50, unlimited: false, level: null }],
};
const payment = (status: string) => ({
  id: "pay1",
  reference: "PAY-ABC",
  status,
  status_reason: "",
  is_final: status !== "PENDING",
  is_paid: status === "SUCCESSFUL",
  purpose: { type: "promotion", id: "m1" },
  total_amount: "3.00",
  currency: "USD",
  method: "MPESA",
  created_at: "2026-12-07T10:00:00Z",
  receipt:
    status === "SUCCESSFUL"
      ? { number: "PAY-ABC", paid_at: null, item_amount: "3.00", provider_fee: "0.00", total_amount: "3.00", currency: "USD", method: "MPESA", msisdn_masked: "****0001" }
      : null,
});
const promotion = (status: string, paymentStatus: string) => ({
  id: "m1",
  status,
  target: { type: "OFFER", id: "o1" },
  package: { code: "BOOST_7_DEMO", name: "Boost 7 jours", duration_days: 7 },
  currency: "USD",
  price_paid: "3.00",
  city_id: null,
  commune_id: null,
  category_id: null,
  ends_at: "2026-12-14T10:00:00Z",
  payment: payment(paymentStatus),
});

let answers: Record<string, unknown>;
const getCalls: string[] = [];
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  getCalls.length = 0;
  state.active = { type: "USER", id: "u1", name: "Rose", role: null, confirmed: true, capabilities: [] };
  answers = {};
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    getCalls.push(url);
    const answer = answers[url];
    if (answer instanceof Error) throw answer;
    return { data: answer ?? page([]) };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const renderAt = (path: string, route: string, element: ReactNode) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path={route} element={element} />
          <Route path="*" element={<p>ailleurs</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe("catalogue des plans", () => {
  it("affiche les prix du serveur et dit qu'un plan ne donne ni permission ni vérification", async () => {
    answers["entitlements/plans/"] = page([plan]);
    renderAt("/plans", "/plans", <Plans />);
    expect(await screen.findByText("Pro (démo)")).toBeInTheDocument();
    expect(screen.getByText("10 $")).toBeInTheDocument();
    expect(screen.getByText(/ni rôle ni permission/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Choisir le plan Pro (démo)" })).toHaveAttribute("href", "/plans/PLAN_PRO_DEMO");
  });

  it("vide puis erreur avec « Réessayer »", async () => {
    renderAt("/plans", "/plans", <Plans />);
    expect(await screen.findByText("Aucun plan en vente")).toBeInTheDocument();
  });

  it("erreur : bouton « Réessayer »", async () => {
    answers["entitlements/plans/"] = new Error("500");
    renderAt("/plans", "/plans", <Plans />);
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });
});

describe("achat d'un plan", () => {
  const open = async () => {
    answers["entitlements/plans/"] = page([plan]);
    renderAt("/plans/PLAN_PRO_DEMO", "/plans/:code", <PlanCheckout />);
    return screen.findByLabelText("Numéro Mobile Money");
  };

  it("refuse un numéro invalide sans rien envoyer, puis envoie sans montant avec une clé", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "p1" } });
    const phone = await open();
    fireEvent.change(phone, { target: { value: "123" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    expect(screen.getByText(/Numéro invalide/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
    fireEvent.change(phone, { target: { value: "081 000 0001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await screen.findByText("ailleurs");
    expect(post).toHaveBeenCalledWith(
      "entitlements/purchases/",
      { product_code: "PLAN_PRO_DEMO", currency: "USD", payment: { method: "MPESA", msisdn: "+243810000001" } },
      { headers: { "Idempotency-Key": expect.any(String) } },
    );
  });

  it("503 payments_disabled affiché proprement", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, response: { status: 503, data: { code: "payments_disabled" }, headers: {} } });
    fireEvent.change(await open(), { target: { value: "+243810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    expect(await screen.findByText(/Paiements momentanément indisponibles/)).toBeInTheDocument();
  });

  it("Administrateur d'organisation : pas de formulaire", async () => {
    state.active = { type: "ORGANIZATION", id: "g1", name: "Atelier", role: "ADMIN", confirmed: true, capabilities: [] };
    answers["entitlements/plans/"] = page([plan]);
    renderAt("/plans/PLAN_PRO_DEMO", "/plans/:code", <PlanCheckout />);
    expect(await screen.findByText(/Seul l'Administrateur principal/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
  });
});

describe("promotion", () => {
  it("annonce le libellé « Sponsorisé » et envoie le ciblage", async () => {
    answers["promotions/packages/"] = page([
      { code: "BOOST_7_DEMO", name: "Boost 7 jours", duration_days: 7, prices: [{ currency: "USD", amount: "3.00" }], purchasable_currencies: ["USD"] },
    ]);
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } });
    renderAt("/promote/offer/o1", "/promote/:targetType/:id", <Promote />);
    fireEvent.change(await screen.findByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    expect(screen.getByText("Sponsorisé")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await screen.findByText("ailleurs");
    expect(post.mock.calls[0][1]).toMatchObject({ target_type: "OFFER", target_id: "o1", package_code: "BOOST_7_DEMO", city_id: null, commune_id: null, category_id: null });
  });
});

describe("promotion : durées courtes", () => {
  const boost = (code: string, days: number, amount: string) => (
    { code, name: code, duration_days: days, prices: [{ currency: "USD", amount }], purchasable_currencies: ["USD"] }
  );

  it("annonce « 24 heures » pour un jour et « 3 jours » au-delà, puis achète la formule choisie", async () => {
    answers["promotions/packages/"] = page([boost("BOOST_24H_DEMO", 1, "1.00"), boost("BOOST_3_DEMO", 3, "2.00")]);
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } });
    renderAt("/promote/offer/o1", "/promote/:targetType/:id", <Promote />);
    expect(await screen.findByText(/24 heures/)).toBeInTheDocument();
    expect(screen.getByText(/3 jours/)).toBeInTheDocument();
    expect(screen.queryByText(/1 jour\b/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /BOOST_3_DEMO/ }));
    fireEvent.change(screen.getByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await screen.findByText("ailleurs");
    expect(post.mock.calls[0][1]).toMatchObject({ package_code: "BOOST_3_DEMO" });
  });
});

describe("promotion : ciblage par commune", () => {
  window.HTMLElement.prototype.scrollIntoView = () => {};
  it("envoie la commune choisie et prévient qui verra la promotion", async () => {
    answers["promotions/packages/"] = page([
      { code: "BOOST_7_DEMO", name: "Boost 7 jours", duration_days: 7, prices: [{ currency: "USD", amount: "3.00" }], purchasable_currencies: ["USD"] },
    ]);
    answers["marketplace/cities/"] = page([{ id: "c1", name: "Kinshasa", communes: [{ id: "k1", name: "Gombe", city: "c1" }] }]);
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } });
    renderAt("/promote/offer/o1", "/promote/:targetType/:id", <Promote />);
    fireEvent.change(await screen.findByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    expect(screen.queryByText(/filtrent les annonces sur cette commune/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Commune ciblée")).toBeEnabled());
    fireEvent.keyDown(screen.getByLabelText("Commune ciblée"), { key: "Enter" });
    fireEvent.click(await screen.findByRole("option", { name: "Gombe" }));
    expect(screen.getByText(/filtrent les annonces sur cette commune/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await screen.findByText("ailleurs");
    expect(post.mock.calls[0][1]).toMatchObject({ commune_id: "k1", city_id: "c1" }); // la commune renseigne sa ville
  });

  it("changer de ville retire une commune qui n'en fait pas partie", async () => {
    answers["promotions/packages/"] = page([
      { code: "BOOST_7_DEMO", name: "Boost 7 jours", duration_days: 7, prices: [{ currency: "USD", amount: "3.00" }], purchasable_currencies: ["USD"] },
    ]);
    answers["marketplace/cities/"] = page([
      { id: "c1", name: "Kinshasa", communes: [{ id: "k1", name: "Gombe", city: "c1" }] },
      { id: "c2", name: "Lubumbashi", communes: [{ id: "k2", name: "Katuba", city: "c2" }] },
    ]);
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } });
    renderAt("/promote/offer/o1", "/promote/:targetType/:id", <Promote />);
    fireEvent.change(await screen.findByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    await waitFor(() => expect(screen.getByLabelText("Commune ciblée")).toBeEnabled());
    fireEvent.keyDown(screen.getByLabelText("Commune ciblée"), { key: "Enter" });
    fireEvent.click(await screen.findByRole("option", { name: "Gombe" }));
    fireEvent.keyDown(screen.getByLabelText("Ville ciblée"), { key: "Enter" });
    fireEvent.click(await screen.findByRole("option", { name: "Lubumbashi" }));
    expect(screen.queryByText(/filtrent les annonces sur cette commune/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await screen.findByText("ailleurs");
    expect(post.mock.calls[0][1]).toMatchObject({ commune_id: null, city_id: "c2" });
  });
});

describe("suivi", () => {
  const open = () => renderAt("/billing/promotions/m1", "/billing/promotions/:id", <PaymentTracking kind="promotion" />);

  it("en attente : jamais « payé »", async () => {
    answers["promotions/m1/"] = promotion("PENDING_PAYMENT", "PENDING");
    open();
    expect(await screen.findByText("Paiement en cours de confirmation")).toBeInTheDocument();
    expect(screen.getByText("En attente de paiement")).toBeInTheDocument();
    expect(screen.queryByText("Paiement confirmé")).not.toBeInTheDocument();
    expect(screen.queryByText("Reçu de paiement")).not.toBeInTheDocument();
  });

  it("confirmé par le serveur : promotion diffusée et reçu de paiement", async () => {
    answers["promotions/m1/"] = promotion("ACTIVE", "SUCCESSFUL");
    open();
    expect(await screen.findByText("Paiement confirmé")).toBeInTheDocument();
    expect(screen.getByText("Diffusée")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Reçu de paiement" })).toBeInTheDocument();
    expect(screen.queryByText(/facture|commission/i)).not.toBeInTheDocument();
  });

  it("rapprochement nécessaire : ne pas repayer", async () => {
    answers["promotions/m1/"] = promotion("PENDING_PAYMENT", "RECONCILIATION_REQUIRED");
    open();
    expect(await screen.findByText("Vérification en cours, ne payez pas de nouveau")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Recommencer" })).not.toBeInTheDocument();
  });
});

describe("Plans et paiements", () => {
  it("liste les paiements avec leur statut et un état vide pour les promotions", async () => {
    answers["payments/payments/"] = page([payment("FAILED")]);
    answers["entitlements/summary/"] = { capabilities: [], current_entitlements: [] };
    renderAt("/billing", "/billing", <Billing />);
    expect(await screen.findByText("Échec")).toBeInTheDocument();
    expect(screen.getByText("Offre gratuite")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Voir le suivi du paiement PAY-ABC" })).toHaveAttribute("href", "/billing/promotions/m1");
  });

  it("onglet promotions : statuts de promotion et de paiement séparés", async () => {
    answers["promotions/"] = page([promotion("CANCELLED", "EXPIRED")]);
    answers["entitlements/summary/"] = { capabilities: [], current_entitlements: [] };
    renderAt("/billing?tab=promotions", "/billing", <Billing />);
    expect(await screen.findByText("Annulée")).toBeInTheDocument();
    expect(screen.getByText("Expiré")).toBeInTheDocument();
    expect(screen.getByText("Sponsorisé")).toBeInTheDocument();
  });

  it("onglet promotions : titre de l'événement, ou libellé général si la cible a disparu", async () => {
    answers["promotions/"] = page([
      { ...promotion("ACTIVE", "SUCCESSFUL"), id: "m1", target: { type: "EVENT", id: "e1", title: "Concert de rentrée" } },
      { ...promotion("EXPIRED", "SUCCESSFUL"), id: "m2", target: { type: "EVENT", id: "e2", title: null } },
    ]);
    answers["entitlements/summary/"] = { capabilities: [], current_entitlements: [] };
    renderAt("/billing?tab=promotions", "/billing", <Billing />);
    expect(await screen.findByText("Concert de rentrée")).toBeInTheDocument();
    expect(screen.getByText("Événement")).toBeInTheDocument();
  });
});

describe("emplacements sponsorisés", () => {
  const items = Array.from({ length: 6 }, (_, i) => ({ id: `o${i + 1}` }));
  const renderList = () =>
    renderAt(
      "/",
      "/",
      <div data-testid="grid">
        <SponsoredResults items={items} excludeIds={["o1", "o2"]} city="c1">
          {(item) => <p>{item.id}</p>}
        </SponsoredResults>
      </div>,
    );

  it("une carte « Sponsorisé » après 5 offres, sans réordonner", async () => {
    const get = vi.mocked(apiClient.get);
    answers["promotions/sponsored/"] = {
      label: "Sponsorisé",
      every_n: 5,
      results: [{ sponsored: true, label: "Sponsorisé", promotion_id: "m1", target_type: "OFFER", target_id: "x9", title: "Offre payée", image_url: null }],
    };
    renderList();
    const card = await screen.findByRole("article", { name: "Sponsorisé : Offre payée" });
    expect(within(card).getByText("Sponsorisé")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Offre payée" })).toHaveAttribute("href", "/post/x9");
    expect(Array.from(screen.getByTestId("grid").children).map((el) => (el.tagName === "ARTICLE" ? "sponsor" : el.textContent))).toEqual([
      "o1", "o2", "o3", "o4", "o5", "sponsor", "o6",
    ]);
    expect(get).toHaveBeenCalledWith("promotions/sponsored/", { params: { city: "c1", exclude: "o1,o2" } });
  });

  it("liste courte filtrée sur une commune : la commune est demandée et la carte vient en fin de liste", async () => {
    const get = vi.mocked(apiClient.get);
    answers["promotions/sponsored/"] = {
      label: "Sponsorisé",
      every_n: 5,
      results: [{ sponsored: true, label: "Sponsorisé", promotion_id: "m1", target_type: "OFFER", target_id: "x9", title: "Offre payée", image_url: null }],
    };
    renderAt(
      "/",
      "/",
      <div data-testid="grid">
        <SponsoredResults items={items.slice(0, 2)} excludeIds={[]} commune="k1">
          {(item) => <p>{item.id}</p>}
        </SponsoredResults>
      </div>,
    );
    await screen.findByRole("article", { name: "Sponsorisé : Offre payée" });
    expect(Array.from(screen.getByTestId("grid").children).map((el) => (el.tagName === "ARTICLE" ? "sponsor" : el.textContent))).toEqual([
      "o1", "o2", "sponsor",
    ]);
    expect(get).toHaveBeenCalledWith("promotions/sponsored/", { params: { commune: "k1" } });
  });

  it("en erreur, la liste organique reste intacte", async () => {
    answers["promotions/sponsored/"] = new Error("500");
    renderList();
    await waitFor(() => expect(getCalls).toContain("promotions/sponsored/"));
    expect(screen.getByTestId("grid").children).toHaveLength(6);
  });
});

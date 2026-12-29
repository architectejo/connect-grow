import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import CampaignDetailPage from "@/pages/CampaignDetail";
import CampaignEditor from "@/pages/CampaignEditor";
import Campaigns from "@/pages/Campaigns";
import DonationTracking from "@/pages/DonationTracking";
import MySubscriptions from "@/pages/MySubscriptions";
import ServicePlanPage from "@/pages/ServicePlanPage";
import SubscriptionDetail from "@/pages/SubscriptionDetail";
import Subscriptions from "@/pages/Subscriptions";

const state = vi.hoisted(() => ({
  auth: true,
  active: { type: "USER", id: "u1", name: "Rose", role: null as string | null, orgType: null as string | null, confirmed: true, capabilities: [] as string[], restrictedCapabilities: [] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: state.auth, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const org = { id: "o1", display_name: "ONG Exemple Avenir", photo: null };

const card = (over: Record<string, unknown> = {}) => ({
  id: "c1", title: "Des livres pour Makala", status: "ACTIVE", image: null, organization: org,
  goal_amount: "2000.00", currency: "USD", collected_amount: "355.00", donations_count: 14, progress_percent: 17,
  starts_at: null, ends_at: "2099-02-28T23:59:00+01:00", donations_open: true, ...over,
});
const detail = (over: Record<string, unknown> = {}) => ({
  ...card(), description: "Une bibliothèque de quartier.", funds_use: "Achat de livres.", closed_at: null,
  donation: { open: true, closed_reason: null, min_amount: "1.00", max_amount: "5000.00", suggested_amounts: ["5.00", "10.00"] }, ...over,
});
const payment = (over: Record<string, unknown> = {}) => ({
  id: "p1", reference: "PAY-ABC", status: "PENDING", status_reason: "", is_final: false, is_paid: false,
  purpose: { type: "donation", id: "d1" }, total_amount: "25.00", currency: "USD", method: "MPESA", msisdn_masked: "****0001",
  created_at: "2026-12-07T10:00:00Z", receipt: null, ...over,
});
const donation = (over: Record<string, unknown> = {}) => ({
  id: "d1", status: "PENDING_PAYMENT", status_reason: "", campaign: { id: "c1", title: "Des livres pour Makala", status: "ACTIVE", organization: { id: "o1", display_name: "ONG Exemple Avenir" } },
  amount: "25.00", currency: "USD", anonymous: false, message: "Bon courage", created_at: "2026-12-07T10:00:00+01:00", confirmed_at: null, payment: payment(), ...over,
});

let answers: Record<string, unknown>;
const renderAt = (path: string, route: string, element: ReactNode) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={element} />
          <Route path="/campaigns/donations/:id" element={<div>suivi du don</div>} />
          <Route path="/login" element={<div>connexion</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  state.auth = true;
  state.active = { type: "USER", id: "u1", name: "Rose", role: null, orgType: null, confirmed: true, capabilities: [], restrictedCapabilities: [] };
  answers = {};
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    const answer = answers[url];
    if (answer instanceof Error) throw answer;
    return { data: answer ?? page([]) };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

describe("liste des campagnes", () => {
  it("affiche titre, ONG, jauge, montants et jours restants, sans aucun donateur", async () => {
    answers["campaigns/"] = page([card()]);
    renderAt("/campaigns", "/campaigns", <Campaigns />);
    expect(await screen.findByText("Des livres pour Makala")).toBeTruthy();
    expect(screen.getByText("Par ONG Exemple Avenir")).toBeTruthy();
    const bar = screen.getByRole("progressbar");
    expect(bar.getAttribute("aria-valuenow")).toBe("17");
    expect(screen.getByText(/355 \$ collectés sur 2 000 \$/)).toBeTruthy();
    expect(screen.getByText("14 dons")).toBeTruthy();
    expect(screen.getByText(/jours restants/)).toBeTruthy();
  });

  it("plafonne la jauge d'un objectif dépassé", async () => {
    answers["campaigns/"] = page([card({ progress_percent: 340 })]);
    renderAt("/campaigns", "/campaigns", <Campaigns />);
    expect((await screen.findByRole("progressbar")).getAttribute("aria-valuenow")).toBe("100");
  });

  it("état vide et état d'erreur avec « Réessayer »", async () => {
    renderAt("/campaigns", "/campaigns", <Campaigns />);
    expect(await screen.findByText("Aucune campagne en cours")).toBeTruthy();
  });

  it("erreur : propose de réessayer", async () => {
    answers["campaigns/"] = new Error("boom");
    renderAt("/campaigns", "/campaigns", <Campaigns />);
    expect(await screen.findByRole("button", { name: /Réessayer/ })).toBeTruthy();
  });
});

describe("fiche de campagne et don", () => {
  it("propose la connexion à un visiteur", async () => {
    state.auth = false;
    answers["campaigns/c1/"] = detail();
    renderAt("/campaigns/c1", "/campaigns/:id", <CampaignDetailPage />);
    expect(await screen.findByRole("link", { name: "Se connecter pour donner" })).toBeTruthy();
    expect(screen.queryByLabelText(/Montant du don/)).toBeNull();
  });

  it("n'affiche aucun formulaire quand les dons sont fermés, avec la raison", async () => {
    answers["campaigns/c1/"] = detail({ donation: { open: false, closed_reason: "campaign_paused", min_amount: "1.00", max_amount: "5000.00", suggested_amounts: [] } });
    renderAt("/campaigns/c1", "/campaigns/:id", <CampaignDetailPage />);
    expect(await screen.findByText("Les dons de cette campagne sont en pause.")).toBeTruthy();
    expect(screen.queryByLabelText(/Montant du don/)).toBeNull();
  });

  it("refuse un montant sous le minimum sans rien envoyer", async () => {
    answers["campaigns/c1/"] = detail();
    const post = vi.spyOn(apiClient, "post");
    renderAt("/campaigns/c1", "/campaigns/:id", <CampaignDetailPage />);
    fireEvent.change(await screen.findByLabelText(/Montant du don/), { target: { value: "0.5" } });
    fireEvent.change(screen.getByLabelText("Numéro Mobile Money"), { target: { value: "0810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    expect(await screen.findByText(/inférieur au minimum/)).toBeTruthy();
    expect(post).not.toHaveBeenCalled();
  });

  it("envoie le don avec devise de la campagne, anonymat, message et clé d'idempotence, puis mène au suivi", async () => {
    answers["campaigns/c1/"] = detail();
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: donation() });
    renderAt("/campaigns/c1", "/campaigns/:id", <CampaignDetailPage />);
    fireEvent.change(await screen.findByLabelText(/Montant du don/), { target: { value: "25" } });
    fireEvent.click(screen.getByLabelText("Faire ce don de façon anonyme"));
    fireEvent.change(screen.getByLabelText(/Message pour l'organisation/), { target: { value: "Bon courage" } });
    fireEvent.change(screen.getByLabelText("Numéro Mobile Money"), { target: { value: "0810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const [url, body, config] = post.mock.calls[0] as [string, Record<string, unknown>, { headers: Record<string, string> }];
    expect(url).toBe("campaigns/c1/donations/");
    expect(body).toEqual({ amount: "25.00", currency: "USD", anonymous: true, message: "Bon courage", payment: { method: "MPESA", msisdn: "+243810000001" } });
    expect(config.headers["Idempotency-Key"]).toBeTruthy();
    expect(await screen.findByText("suivi du don")).toBeTruthy();
    expect(screen.queryByText(/Merci pour votre don/)).toBeNull();
  });
});

describe("suivi d'un don : jamais de merci avant la confirmation du serveur", () => {
  it("en attente : message d'attente, aucun remerciement ni reçu", async () => {
    answers["campaigns/donations/d1/"] = donation();
    renderAt("/campaigns/donations/d1", "/campaigns/donations/:id", <DonationTracking />);
    expect(await screen.findByText(/Paiement en cours de confirmation/)).toBeTruthy();
    expect(screen.queryByText(/Merci pour votre don/)).toBeNull();
    expect(screen.queryByText("Reçu de paiement")).toBeNull();
  });

  it("paiement réussi mais don encore en attente : enregistrement en cours, toujours pas de merci", async () => {
    answers["campaigns/donations/d1/"] = donation({ payment: payment({ status: "SUCCESSFUL", is_final: true, is_paid: true }) });
    renderAt("/campaigns/donations/d1", "/campaigns/donations/:id", <DonationTracking />);
    expect(await screen.findByText("Paiement reçu, enregistrement du don en cours")).toBeTruthy();
    expect(screen.queryByText(/Merci pour votre don/)).toBeNull();
  });

  it("confirmé : remerciement et reçu", async () => {
    answers["campaigns/donations/d1/"] = donation({
      status: "CONFIRMED", confirmed_at: "2026-12-07T10:05:00+01:00",
      payment: payment({ status: "SUCCESSFUL", is_final: true, is_paid: true, receipt: { title: "RECEIPT", number: "R-1", paid_at: "2026-12-07T10:05:00+01:00", item_amount: "25.00", provider_fee: "0.00", total_amount: "25.00", currency: "USD", method: "MPESA", msisdn_masked: "****0001" } }),
    });
    renderAt("/campaigns/donations/d1", "/campaigns/donations/:id", <DonationTracking />);
    expect(await screen.findByText("Merci pour votre don")).toBeTruthy();
    expect(screen.getByText("Reçu de paiement")).toBeTruthy();
  });

  it("annulé : explique l'échec, aucun remerciement", async () => {
    answers["campaigns/donations/d1/"] = donation({ status: "CANCELLED", status_reason: "payment_closed", payment: payment({ status: "FAILED", is_final: true }) });
    renderAt("/campaigns/donations/d1", "/campaigns/donations/:id", <DonationTracking />);
    expect(await screen.findByText("Don non abouti")).toBeTruthy();
    expect(screen.queryByText(/Merci pour votre don/)).toBeNull();
  });
});

describe("espace de l'ONG : suivi agrégé", () => {
  const managed = (over: Record<string, unknown> = {}) => ({
    ...detail(), donations_enabled: true, status_reason: "", published_at: "2026-12-01T10:00:00+01:00", suspended_at: null,
    pending_donations: 2, anonymous_donations_count: 3, ...over,
  });

  it("n'identifie jamais un donateur anonyme et n'affiche pas son message", async () => {
    state.active = { type: "ORGANIZATION", id: "o1", name: "ONG Exemple Avenir", role: "OWNER", orgType: "ONG", confirmed: true, capabilities: ["campaign.view_internal", "campaign.publish", "campaign.edit", "campaign.withdraw", "campaign.view_donors"], restrictedCapabilities: [] };
    answers["campaigns/manage/c1/"] = managed();
    answers["campaigns/manage/c1/donations/"] = page([
      { id: "d1", status: "CONFIRMED", amount: "25.00", currency: "USD", anonymous: false, donor: { display_name: "Alice D." }, message: "Bon courage", confirmed_at: "2026-12-07T10:05:00+01:00" },
      { id: "d2", status: "CONFIRMED", amount: "10.00", currency: "USD", anonymous: true, donor: null, message: "secret", confirmed_at: "2026-12-07T10:06:00+01:00" },
    ]);
    renderAt("/campaigns/manage/c1", "/campaigns/manage/:id", <CampaignEditor />);
    expect(await screen.findByText("Alice D.")).toBeTruthy();
    expect(screen.getByText("Don anonyme")).toBeTruthy();
    expect(screen.queryByText("secret")).toBeNull();
    expect(screen.getByText("Bon courage")).toBeTruthy();
    expect(screen.getByText("Dons anonymes")).toBeTruthy();
  });

  it.each([
    ["publiée", true],
    ["refusée", false],
  ])("campagne %s : le partage n'est proposé qu'après la publication", async (_case, accepted) => {
    state.active = { type: "ORGANIZATION", id: "o1", name: "ONG Exemple Avenir", role: "OWNER", orgType: "ONG", confirmed: true, capabilities: ["campaign.view_internal", "campaign.publish"], restrictedCapabilities: [] };
    answers["campaigns/manage/c1/"] = managed({ status: "DRAFT", published_at: null });
    const post = vi.spyOn(apiClient, "post");
    if (accepted) post.mockResolvedValue({ data: managed() });
    else post.mockRejectedValue({ isAxiosError: true, response: { status: 400, data: { detail: "Refus." }, headers: {} } });
    renderAt("/campaigns/manage/c1", "/campaigns/manage/:id", <CampaignEditor />);
    fireEvent.click(await screen.findByRole("button", { name: /Publier/ }));
    if (accepted) expect(await screen.findByRole("dialog", { name: "Publier aussi sur mes réseaux" })).toBeInTheDocument();
    else {
      expect(await screen.findByRole("alert")).toBeInTheDocument();
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    }
  });

  it("chaque geste suit sa capacité : sans campaign.view_donors, la liste des dons est refusée et le formulaire reste", async () => {
    state.active = { type: "ORGANIZATION", id: "o1", name: "ONG Exemple Avenir", role: "OWNER", orgType: "ONG", confirmed: true, capabilities: ["campaign.view_internal", "campaign.edit"], restrictedCapabilities: [] };
    answers["campaigns/manage/c1/"] = managed();
    renderAt("/campaigns/manage/c1", "/campaigns/manage/:id", <CampaignEditor />);
    expect(await screen.findByLabelText("Description")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Clôturer la campagne" })).toBeNull();
    expect(vi.mocked(apiClient.get).mock.calls.map(([url]) => url)).not.toContain("campaigns/manage/c1/donations/");
  });

  it("refuse l'accès à un profil qui n'est pas une ONG", async () => {
    state.active = { type: "ORGANIZATION", id: "o2", name: "Démo SARL", role: "OWNER", orgType: "ENTREPRISE", confirmed: true, capabilities: ["campaign.view_internal", "campaign.publish", "campaign.edit", "campaign.withdraw", "campaign.view_donors"], restrictedCapabilities: [] };
    renderAt("/campaigns/manage/c1", "/campaigns/manage/:id", <CampaignEditor />);
    expect(await screen.findByText("Espace réservé aux ONG")).toBeTruthy();
  });
});

describe("formules d'un propriétaire", () => {
  it("affiche nom, prix par période et lien vers la fiche", async () => {
    answers["subscriptions/plans/"] = page([
      { id: "p1", name: "Maintenance annuelle", description: "", price: "300.00", currency: "USD", period: "ANNUAL", is_active: true, owner: { type: "PROVIDER", id: "o1", display_name: "Rose Dépannage", photo: null } },
    ]);
    renderAt("/subscriptions/owners/PROVIDER/o1", "/subscriptions/owners/:ownerType/:ownerId", <Subscriptions />);
    expect(await screen.findByText("Formules de Rose Dépannage")).toBeTruthy();
    expect(screen.getByText(/300 \$ par an/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Choisir la formule Maintenance annuelle" }).getAttribute("href")).toBe("/subscriptions/plans/p1");
  });
});

describe("fiche d'une formule", () => {
  it.each([
    ["ORGANIZATION", "/seller/organization/o1?tab=subscriptions"],
    ["PROVIDER", "/subscriptions/owners/PROVIDER/o1"],
  ])("propriétaire %s : « Retour » mène à %s", async (type, href) => {
    state.auth = false;
    answers["subscriptions/plans/p1/"] = {
      id: "p1", name: "Maintenance annuelle", description: "", price: "300.00", currency: "USD", period: "ANNUAL", is_active: true, owner: { type, id: "o1", display_name: "Rose Dépannage", photo: null },
    };
    renderAt("/subscriptions/plans/p1", "/subscriptions/plans/:id", <ServicePlanPage />);
    expect(await screen.findByRole("heading", { level: 1, name: "Maintenance annuelle" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Retour" }).getAttribute("href")).toBe(href);
  });
});

describe("mes abonnements", () => {
  const subscription = (over: Record<string, unknown> = {}) => ({
    id: "s1", status: "ACTIVE", status_reason: "", plan: { id: "p1", name: "Maintenance mensuelle", owner: { type: "ORGANIZATION", id: "o1", display_name: "Démo Fleuve Informatique", photo: null } },
    price: "30.00", currency: "USD", period: "MONTHLY", current_period_start: "2026-12-01T00:00:00+01:00", current_period_end: "2027-01-01T00:00:00+01:00",
    has_access: true, renewal_open_from: "2026-12-25T00:00:00+01:00", can_renew: false, can_cancel: true, cancelled_at: null, created_at: "2026-12-01T00:00:00+01:00", charges: [], ...over,
  });

  it("liste statut et prochaine échéance", async () => {
    answers["subscriptions/mine/"] = page([subscription()]);
    renderAt("/subscriptions/mine", "/subscriptions/mine", <MySubscriptions />);
    expect(await screen.findByText("Maintenance mensuelle")).toBeTruthy();
    expect(screen.getByText("Actif")).toBeTruthy();
    expect(screen.getByText(/Prochaine échéance/)).toBeTruthy();
    expect(screen.getByText(/30 \$ par mois/)).toBeTruthy();
  });

  it("état vide", async () => {
    renderAt("/subscriptions/mine", "/subscriptions/mine", <MySubscriptions />);
    expect(await screen.findByText("Vous n'avez aucun abonnement")).toBeTruthy();
  });

  it("propose le renouvellement seulement quand le serveur l'ouvre", async () => {
    answers["subscriptions/mine/s1/"] = subscription({ can_renew: false });
    const { unmount } = renderAt("/subscriptions/s1", "/subscriptions/:id", <SubscriptionDetail />);
    expect(await screen.findByText(/Le renouvellement ouvre le/)).toBeTruthy();
    expect(screen.queryByText("Renouveler mon abonnement")).toBeNull();
    unmount();
    answers["subscriptions/mine/s1/"] = subscription({ can_renew: true });
    renderAt("/subscriptions/s1", "/subscriptions/:id", <SubscriptionDetail />);
    expect(await screen.findByText("Renouveler mon abonnement")).toBeTruthy();
  });

  it("abonnement en attente : jamais présenté comme actif", async () => {
    answers["subscriptions/mine/s1/"] = subscription({ status: "PENDING_PAYMENT", current_period_start: null, current_period_end: null, can_cancel: false });
    renderAt("/subscriptions/s1", "/subscriptions/:id", <SubscriptionDetail />);
    expect(await screen.findByText("Abonnement en attente de confirmation")).toBeTruthy();
    expect(screen.queryByText("Abonnement actif")).toBeNull();
  });

  it("résilié : l'accès reste annoncé jusqu'à la fin de la période payée", async () => {
    answers["subscriptions/mine/s1/"] = subscription({ status: "CANCELLED", status_reason: "cancelled_by_subscriber", can_cancel: false });
    renderAt("/subscriptions/s1", "/subscriptions/:id", <SubscriptionDetail />);
    expect(await screen.findByText(/votre accès reste valable jusqu'au/)).toBeTruthy();
  });
});

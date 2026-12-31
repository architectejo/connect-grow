import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { BottomNav } from "@/components/layout/BottomNav";
import EventDetailPage from "@/pages/EventDetail";
import EventOrder from "@/pages/EventOrder";
import Events from "@/pages/Events";
import EventsManage from "@/pages/EventsManage";
import MyTickets from "@/pages/MyTickets";
import type { ManagedEvent } from "@/api/types";
import { CheckInScanner } from "./CheckInScanner";
import { EventActions } from "./EventActions";
import { TicketTypesPanel } from "./TicketTypesPanel";

const state = vi.hoisted(() => ({
  auth: true,
  active: { type: "USER", id: "u1", name: "Rose", role: null as string | null, confirmed: true, capabilities: [] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: state.auth, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const TOKEN = "CPT1.0123456789abcdef0123456789abcdef.AbCdEfGhIjKlMnOpQrStUvWxYz012345";

const card = (over: Record<string, unknown> = {}) => ({
  id: "e1", title: "Concert Démo", status: "PUBLISHED",
  starts_at: "2026-12-20T18:00:00+01:00", ends_at: "2026-12-20T22:00:00+01:00",
  city: { id: "c1", name: "Kinshasa" }, commune: { id: "m1", name: "Gombe" }, venue_name: "Salle Démo", image: null,
  organizer: { type: "ORGANIZATION", id: "o1", display_name: "Démo Scène Events", photo: null },
  is_free: false, price_from: [{ currency: "USD", amount: "10.00" }], sold_out: false, ...over,
});
const ticketType = (over: Record<string, unknown> = {}) => ({
  id: "t1", name: "Standard", description: "", price: "10.00", currency: "USD", is_free: false, remaining: 97, sold_out: false,
  max_per_order: 5, sales_start: null, sales_end: null, on_sale: true, ...over,
});
const detail = (over: Record<string, unknown> = {}) => ({
  ...card(), description: "Une soirée.", address: "Avenue Exemple 1", previous_starts_at: null, cancellation_message: "",
  ticketing_available: true, ticket_types: [ticketType()], ...over,
});
const ref = { id: "e1", title: "Concert Démo", status: "PUBLISHED", starts_at: "2026-12-20T18:00:00+01:00", ends_at: "2026-12-20T22:00:00+01:00", venue_name: "Salle Démo" };
const ticket = (over: Record<string, unknown> = {}) => ({
  id: "k1", code: "TKT-7KQ2M9XA", status: "VALID", event: ref, ticket_type: { id: "t1", name: "Standard" }, qr_token: TOKEN,
  issued_at: "2026-12-07T10:00:00+01:00", checked_in_at: null, ...over,
});
const payment = (over: Record<string, unknown> = {}) => ({
  id: "p1", reference: "PAY-ABC", status: "PENDING", status_reason: "", is_final: false, is_paid: false,
  purpose: { type: "ticket", id: "o1" }, total_amount: "20.00", currency: "USD", method: "MPESA", msisdn_masked: "****0001",
  created_at: "2026-12-07T10:00:00Z", receipt: null, ...over,
});
const order = (over: Record<string, unknown> = {}) => ({
  id: "o1", status: "PENDING_PAYMENT", status_reason: "", refund_requested: false, event: ref, ticket_type: { id: "t1", name: "Standard" },
  quantity: 2, unit_price: "10.00", total_amount: "20.00", currency: "USD", reserved_until: "2026-12-07T10:15:00+01:00",
  created_at: "2026-12-07T10:00:00+01:00", payment: payment(), tickets: [], ...over,
});

let answers: Record<string, unknown>;
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  state.auth = true;
  state.active = { type: "USER", id: "u1", name: "Rose", role: null, confirmed: true, capabilities: [] };
  answers = { "marketplace/cities/": [{ id: "c1", name: "Kinshasa", communes: [{ id: "m1", name: "Gombe", city: "c1" }] }] };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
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

describe("liste et calendrier", () => {
  it("affiche les événements avec leur lien d'agenda et passe au calendrier d'une ville", async () => {
    answers["events/"] = { count: 1, next: null, previous: null, results: [card()] };
    answers["events/calendar/"] = { city: { id: "c1", name: "Kinshasa" }, month: "2026-12", timezone: "Africa/Kinshasa", count: 1, days: [{ date: "2026-12-20", events: [card()] }] };
    renderAt("/events", "/events", <Events />);
    expect(await screen.findByRole("link", { name: "Concert Démo" })).toHaveAttribute("href", "/events/e1");
    expect(screen.getByRole("link", { name: /Ajouter l'événement « Concert Démo » à mon agenda/ })).toHaveAttribute("href", expect.stringContaining("/events/e1/ics/"));
    expect(screen.getByText("À partir de 10 $")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Calendrier" }));
    expect(await screen.findByRole("grid")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: /20 décembre 2026/ })).toBeInTheDocument();
  });

  it("vide : message et suggestion ; erreur : « Réessayer »", async () => {
    renderAt("/events", "/events", <Events />);
    expect(await screen.findByText("Aucun événement ne correspond")).toBeInTheDocument();
  });

  it("erreur du serveur : bouton « Réessayer »", async () => {
    answers["events/"] = new Error("500");
    renderAt("/events", "/events", <Events />);
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });
});

describe("visiteur non connecté : accès aux événements", () => {
  it("liste et calendrier sans demande de connexion", async () => {
    state.auth = false;
    answers["events/calendar/"] = { city: { id: "c1", name: "Kinshasa" }, month: "2026-12", timezone: "Africa/Kinshasa", count: 1, days: [{ date: "2026-12-20", events: [card()] }] };
    renderAt("/events", "/events", <Events />);
    fireEvent.click(screen.getByRole("button", { name: "Calendrier" }));
    expect(await screen.findByRole("heading", { name: /20 décembre 2026/ })).toBeInTheDocument();
    expect(screen.queryByText("ailleurs")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /connecter/ })).not.toBeInTheDocument();
  });

  it("calendrier : villes illisibles, « Réessayer » plutôt qu'un chargement sans fin", async () => {
    state.auth = false;
    answers["marketplace/cities/"] = new Error("500");
    renderAt("/events", "/events", <Events />);
    fireEvent.click(screen.getByRole("button", { name: "Calendrier" }));
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });

  it("barre mobile : lien « Événements » direct", () => {
    state.auth = false;
    renderAt("/", "/", <BottomNav />);
    expect(screen.getByRole("link", { name: "Événements" })).toHaveAttribute("href", "/events");
  });
});

describe("fiche et achat", () => {
  const open = (extra: Record<string, unknown> = {}) => {
    answers["events/e1/"] = detail(extra);
    return renderAt("/events/e1", "/events/:id", <EventDetailPage />);
  };

  it("affiche prix, places restantes et lieu public", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "Concert Démo" })).toBeInTheDocument();
    expect(screen.getByText("97 places restantes")).toBeInTheDocument();
    expect(screen.getByText("Avenue Exemple 1")).toBeInTheDocument();
    expect(screen.getAllByText("10 $").length).toBeGreaterThan(0);
  });

  it("type complet : non sélectionnable, message « Complet »", async () => {
    open({ ticket_types: [ticketType({ sold_out: true, remaining: 0 })] });
    expect(await screen.findByText("Il n'y a plus de billet disponible pour cet événement.")).toBeInTheDocument();
    expect(screen.getByRole("radio")).toBeDisabled();
  });

  const nextOf = (name: string) =>
    new URL(screen.getByRole("link", { name }).getAttribute("href") ?? "", "http://x").searchParams.get("next");

  it("non connecté : choisit type et quantité, puis inscription (principale) ou connexion avec retour", async () => {
    state.auth = false;
    const post = vi.spyOn(apiClient, "post");
    open({ ticket_types: [ticketType(), ticketType({ id: "t2", name: "VIP", price: "25.00" })] });
    fireEvent.click(await screen.findByRole("radio", { name: /VIP/ }));
    for (let i = 0; i < 2; i++) fireEvent.click(screen.getByRole("button", { name: "Ajouter un billet" }));
    expect(screen.getByText("75 $")).toBeInTheDocument();
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Créer un compte" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Acheter" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent("Un compte est obligatoire pour acheter des billets.");
    expect(screen.getByRole("link", { name: "Créer un compte" }).getAttribute("href")).toMatch(/^\/register\?next=/);
    expect(screen.getByRole("link", { name: /me connecter/ }).getAttribute("href")).toMatch(/^\/login\?next=/);
    expect(nextOf("Créer un compte")).toBe("/events/e1?type=t2&qty=3");
    expect(nextOf("J'ai déjà un compte, me connecter")).toBe("/events/e1?type=t2&qty=3");
    expect(post).not.toHaveBeenCalled();
  });

  it("retour connecté : choix repris, aucun achat automatique", async () => {
    const post = vi.spyOn(apiClient, "post");
    answers["events/e1/"] = detail({ ticket_types: [ticketType(), ticketType({ id: "t2", name: "VIP", price: "25.00" })] });
    renderAt("/events/e1?type=t2&qty=3", "/events/:id", <EventDetailPage />);
    expect(await screen.findByRole("radio", { name: /VIP/ })).toBeChecked();
    expect(document.getElementById("ticket-quantity")).toHaveTextContent("3");
    expect(screen.getByText("75 $")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("paramètres invalides : ignorés", async () => {
    answers["events/e1/"] = detail();
    renderAt("/events/e1?type=inconnu&qty=4", "/events/:id", <EventDetailPage />);
    expect(await screen.findByRole("radio", { name: /Standard/ })).toBeChecked();
    expect(screen.getByRole("button", { name: "Retirer un billet" })).toBeDisabled();
  });

  it("billet gratuit : quantité multiple et plafond par compte annoncé", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: order({ status: "CONFIRMED", payment: null }) });
    open({ is_free: true, ticket_types: [ticketType({ price: "0.00", is_free: true })] });
    const add = await screen.findByRole("button", { name: "Ajouter un billet" });
    for (let i = 0; i < 3; i++) fireEvent.click(add);
    expect(screen.getByText(/Billets gratuits : 5 au plus par compte/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Obtenir mon billet gratuit" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toEqual({ ticket_type_id: "t1", quantity: 4 });
  });

  it("paiement : numéro invalide refusé sans envoi ; envoi sans montant puis suivi de la commande", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: order() });
    open();
    const phone = await screen.findByLabelText("Numéro Mobile Money");
    fireEvent.click(screen.getByRole("button", { name: "Ajouter un billet" }));
    expect(screen.getByText("20 $")).toBeInTheDocument();
    fireEvent.change(phone, { target: { value: "123" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    expect(post).not.toHaveBeenCalled();
    fireEvent.change(phone, { target: { value: "081 000 0001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await screen.findByText("ailleurs");
    expect(post.mock.calls[0][0]).toBe("events/e1/orders/");
    expect(post.mock.calls[0][1]).toEqual({ ticket_type_id: "t1", quantity: 2, payment: { method: "MPESA", msisdn: "+243810000001" } });
    expect((post.mock.calls[0][2] as { headers: Record<string, string> }).headers["Idempotency-Key"]).toBeTruthy();
  });

  it("billet gratuit : émission directe sans paiement", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: order({ status: "CONFIRMED", payment: null }) });
    open({ is_free: true, ticket_types: [ticketType({ price: "0.00", is_free: true })] });
    fireEvent.click(await screen.findByRole("button", { name: "Obtenir mon billet gratuit" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toEqual({ ticket_type_id: "t1", quantity: 1 });
  });

  it("refus « complet » du serveur : message en français avec les places restantes", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, response: { status: 409, data: { code: "sold_out", remaining: 1 }, headers: {} } });
    open();
    fireEvent.change(await screen.findByLabelText("Numéro Mobile Money"), { target: { value: "0810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    expect(await screen.findByText("Il n'y a plus assez de places. Places restantes : 1.")).toBeInTheDocument();
  });

  it("événement annulé : message public et aucun achat", async () => {
    open({ status: "CANCELLED", cancellation_message: "Pour cause de pluie." });
    expect(await screen.findByText("Pour cause de pluie.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
  });
});

describe("suivi d'une commande (règle 7)", () => {
  const open = (o: unknown) => {
    answers["events/orders/o1/"] = o;
    return renderAt("/events/orders/o1", "/events/orders/:id", <EventOrder />);
  };

  it("en attente : jamais « confirmée », aucun billet ni QR", async () => {
    open(order());
    expect(await screen.findByText(/Validez le paiement sur votre téléphone/)).toBeInTheDocument();
    expect(screen.queryByText("Commande confirmée")).not.toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("confirmée par le serveur : billets et QR (image, sans afficher le jeton)", async () => {
    const { container } = open(order({ status: "CONFIRMED", payment: payment({ status: "SUCCESSFUL", is_final: true, is_paid: true }), tickets: [ticket()] }));
    expect(await screen.findByText("Commande confirmée")).toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "QR code du billet TKT-7KQ2M9XA" })).toBeInTheDocument();
    expect(container.textContent).not.toContain("CPT1.");
  });

  it("échec du paiement : commande annulée, pas de billet", async () => {
    open(order({ status: "CANCELLED", status_reason: "payment_closed", payment: payment({ status: "FAILED", is_final: true }) }));
    expect(await screen.findByText("Commande annulée")).toBeInTheDocument();
    expect(screen.getByText(/Aucun billet n'a été émis/)).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("paiement tardif sans place : demande de remboursement signalée, aucun remboursement automatique", async () => {
    open(order({ status: "EXPIRED", status_reason: "sold_out", refund_requested: true, payment: payment({ status: "SUCCESSFUL", is_final: true, is_paid: true }) }));
    expect(await screen.findByText(/demande de remboursement est ouverte/)).toBeInTheDocument();
  });
});

describe("mes billets", () => {
  it("QR pour un billet valide, état « utilisé » sans QR", async () => {
    answers["events/tickets/"] = page([ticket(), ticket({ id: "k2", code: "TKT-USED0001", status: "USED", checked_in_at: "2026-12-20T18:05:00+01:00" })]);
    renderAt("/events/tickets", "/events/tickets", <MyTickets />);
    expect(await screen.findByRole("img", { name: "QR code du billet TKT-7KQ2M9XA" })).toBeInTheDocument();
    expect(screen.getAllByRole("img")).toHaveLength(1);
    expect(screen.getByText(/Billet utilisé le/)).toBeInTheDocument();
  });

  it("vide et erreur", async () => {
    renderAt("/events/tickets", "/events/tickets", <MyTickets />);
    expect(await screen.findByText("Aucun billet")).toBeInTheDocument();
  });

  it("erreur : « Réessayer »", async () => {
    answers["events/tickets/"] = new Error("500");
    renderAt("/events/tickets", "/events/tickets", <MyTickets />);
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });
});

describe("espace organisateur", () => {
  it("profil personnel : accès expliqué, aucune requête vers manage/", async () => {
    const get = apiClient.get as unknown as ReturnType<typeof vi.fn>;
    renderAt("/events/manage", "/events/manage", <EventsManage />);
    expect(await screen.findByText("Réservé aux organisateurs")).toBeInTheDocument();
    expect(get.mock.calls.some((c) => String(c[0]).startsWith("events/manage"))).toBe(false);
  });

  it("organisation : liste, création et contrôle proposés", async () => {
    state.active = { type: "ORGANIZATION", id: "o1", name: "Démo Scène", role: "OWNER", confirmed: true, capabilities: ["event.publish", "event.check_in", "event.view_internal"] };
    answers["events/manage/"] = page([{ ...detail(), published_at: null, cancelled_at: null, ticket_types: [] }]);
    renderAt("/events/manage", "/events/manage", <EventsManage />);
    expect(await screen.findByText("Concert Démo")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Créer un événement" })).toHaveAttribute("href", "/events/manage/new");
    expect(screen.getByRole("link", { name: "Contrôler les entrées" })).toHaveAttribute("href", "/events/manage/e1/scan");
  });

  it.each([
    ["publié", true],
    ["refusé", false],
  ])("événement %s : le partage n'est proposé qu'après la publication", async (_case, accepted) => {
    state.active = { type: "ORGANIZATION", id: "o1", name: "Démo Scène", role: "OWNER", confirmed: true, capabilities: ["event.view_internal", "event.publish"] };
    const event = { ...detail(), published_at: null, cancelled_at: null, ticket_types: [] };
    const post = vi.spyOn(apiClient, "post");
    if (accepted) post.mockResolvedValue({ data: event } as never);
    else post.mockRejectedValue({ isAxiosError: true, response: { status: 403, data: { detail: "Refus.", code: "DENY_PERMISSION" }, headers: {} } });
    renderAt("/", "/", <EventActions event={{ ...event, status: "DRAFT" } as unknown as ManagedEvent} />);
    fireEvent.click(screen.getByRole("button", { name: /Publier/ }));
    if (accepted) expect(await screen.findByRole("dialog", { name: "Publier aussi sur mes réseaux" })).toBeInTheDocument();
    else {
      expect(await screen.findByRole("alert")).toBeInTheDocument();
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    }
  });

  it("annulation refusée à un éditeur, des billets étant émis : le refus dit qui peut annuler", async () => {
    state.active = { type: "ORGANIZATION", id: "o1", name: "Démo Scène", role: "EDITOR", confirmed: true, capabilities: ["event.view_internal", "event.edit", "event.cancel"] };
    vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, response: { status: 403, data: { detail: "Refus.", code: "DENY_PERMISSION" }, headers: {} } });
    renderAt("/", "/", <EventActions event={{ ...detail(), published_at: null, cancelled_at: null } as unknown as ManagedEvent} />);
    fireEvent.click(screen.getByRole("button", { name: "Annuler l'événement" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Annuler l'événement" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/seul un administrateur principal ou un administrateur de l'organisation peut le faire/);
  });

  it("type de billets : le nom est limité à 60 caractères, comme l'API, et le message le dit", async () => {
    renderAt("/", "/", <TicketTypesPanel event={{ ...detail(), ticket_types: [] } as unknown as ManagedEvent} canEdit />);
    fireEvent.click(screen.getByRole("button", { name: "Ajouter un type" }));
    expect(screen.getByLabelText("Nom")).toHaveAttribute("maxlength", "60");
    fireEvent.click(screen.getByRole("button", { name: "Ajouter" }));
    expect(await screen.findByText("Indiquez un nom (60 caractères au plus).")).toBeInTheDocument();
  });

  it.each([
    [6, "Max. par commande laissé vide : 6 billets au plus par commande."],
    [1, "Max. par commande laissé vide : 1 billet au plus par commande."],
  ])("type de billets : plafond par défaut du serveur (%i) annoncé avant l'ajout, sans être envoyé", async (default_max_per_order, text) => {
    const event = { ...detail(), published_at: null, cancelled_at: null, ticket_types: [], default_max_per_order } as unknown as ManagedEvent;
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: event });
    renderAt("/", "/", <TicketTypesPanel event={event} canEdit />);
    fireEvent.click(screen.getByRole("button", { name: "Ajouter un type" }));
    expect(screen.getByLabelText("Max. par commande")).toHaveAccessibleDescription(text);
    expect(screen.getByLabelText("Max. par commande")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Nom"), { target: { value: "Standard" } });
    fireEvent.change(screen.getByLabelText("Prix"), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText("Places"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "Ajouter" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).not.toHaveProperty("max_per_order");
  });

  it("type de billets : plafond laissé vide annoncé sans inventer de nombre, puis celui du serveur affiché", async () => {
    const type = { id: "t9", name: "Standard", description: "", price: "10.00", currency: "USD", is_free: false, remaining: 100, sold_out: false, max_per_order: 7, sales_start: null, sales_end: null, on_sale: true, quota: 100, sold: 0, held: 0, is_active: true };
    const managed = (ticket_types: unknown[]) => ({ ...detail(), published_at: null, cancelled_at: null, ticket_types }) as unknown as ManagedEvent;
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: managed([type]) });
    const { unmount } = renderAt("/", "/", <TicketTypesPanel event={managed([])} canEdit />);
    fireEvent.click(screen.getByRole("button", { name: "Ajouter un type" }));
    const max = screen.getByLabelText("Max. par commande");
    expect(max).toHaveAccessibleDescription(expect.stringContaining("le plafond par défaut de la plateforme s'applique"));
    expect(max).toHaveAccessibleDescription(expect.not.stringMatching(/\d/)); // serveur qui ne donne pas encore la valeur
    fireEvent.change(screen.getByLabelText("Nom"), { target: { value: "Standard" } });
    fireEvent.change(screen.getByLabelText("Prix"), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText("Places"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "Ajouter" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).not.toHaveProperty("max_per_order");
    unmount();

    renderAt("/", "/", <TicketTypesPanel event={managed([type])} canEdit />);
    expect(screen.getByText("7 billets au plus par commande")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
    expect(screen.getByLabelText("Max. par commande")).toHaveAccessibleDescription("Max. par commande laissé vide : le plafond actuel ne change pas.");
  });
});

describe("contrôle des entrées", () => {
  const verifyWith = (value: string) => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CheckInScanner eventId="e1" />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value } });
    fireEvent.click(screen.getByRole("button", { name: "Valider l'entrée" }));
  };
  const apiError = (status: number, data: Record<string, unknown>) => ({ isAxiosError: true, response: { status, data, headers: {} } });

  it("valide seulement après la réponse « accepted » du serveur", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { result: "accepted", ticket: { code: "TKT-1", ticket_type: "Standard", status: "USED", checked_in_at: "2026-12-20T18:05:00+01:00" } } });
    verifyWith(TOKEN);
    expect(await screen.findByText("Entrée valide")).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("events/manage/e1/check-in/", { token: TOKEN }, { timeout: 10_000 });
  });

  it("déjà utilisé : affiche l'heure du premier scan", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(409, { code: "ticket_already_used", first_scanned_at: "2026-12-20T18:05:00+01:00", ticket_code: "TKT-1", ticket_type: "Standard" }));
    verifyWith(TOKEN);
    expect(await screen.findByText("Billet déjà utilisé")).toBeInTheDocument();
    expect(screen.getByText(/déjà scanné le 20 décembre à 18:05/)).toBeInTheDocument();
  });

  it("invalide : refusé par le serveur, ou saisie impossible sans appel réseau", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(apiError(400, { code: "ticket_invalid" }));
    verifyWith(TOKEN);
    expect(await screen.findByText("Billet invalide")).toBeInTheDocument();
    post.mockClear();
    fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value: "n'importe quoi" } });
    fireEvent.click(screen.getByRole("button", { name: "Valider l'entrée" }));
    expect(post).not.toHaveBeenCalled();
  });

  it("sans BarcodeDetector : saisie manuelle seule, explication affichée", () => {
    verifyWith("x");
    expect(screen.getByText(/ne sait pas lire les QR codes avec la caméra/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Activer la caméra" })).not.toBeInTheDocument();
  });

  it("réseau coupé : jamais présenté comme valide", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true });
    verifyWith(TOKEN);
    expect(await screen.findByText("Pas de réponse")).toBeInTheDocument();
    expect(screen.queryByText("Entrée valide")).not.toBeInTheDocument();
  });

  describe("vérification sans consommation", () => {
    const verifyTicketWith = (value: string) => {
      render(
        <QueryClientProvider client={new QueryClient()}>
          <CheckInScanner eventId="e1" />
        </QueryClientProvider>,
      );
      fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value } });
      fireEvent.click(screen.getByRole("button", { name: "Vérifier le billet" }));
    };

    it("authentique : type affiché, rappel que l'entrée n'est pas validée, appel au point de lecture seule", async () => {
      const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { status: "authentic", ticket_type: "VIP", event: "Concert Démo", event_status: "PUBLISHED" } });
      verifyTicketWith(TOKEN);
      expect(await screen.findByText("Billet authentique")).toBeInTheDocument();
      expect(screen.getByText("Billet VIP pour cet événement.")).toBeInTheDocument();
      expect(screen.getByText(/l'entrée n'est pas enregistrée/)).toBeInTheDocument();
      expect(post).toHaveBeenCalledWith("events/manage/e1/verify/", { token: TOKEN }, { timeout: 10_000 });
      expect(post).not.toHaveBeenCalledWith("events/manage/e1/check-in/", expect.anything(), expect.anything());
    });

    it("déjà utilisé : heure affichée", async () => {
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: { status: "used", ticket_type: "VIP", checked_in_at: "2026-12-20T18:05:00+01:00" } });
      verifyTicketWith(TOKEN);
      expect(await screen.findByText("Billet déjà utilisé")).toBeInTheDocument();
      expect(screen.getByText(/utilisé le 20 décembre à 18:05/)).toBeInTheDocument();
    });

    it("événement annulé : avertissement sous le résultat ; champ absent toléré", async () => {
      const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { status: "authentic", ticket_type: "VIP", event_status: "CANCELLED" } });
      verifyTicketWith(TOKEN);
      expect(await screen.findByText("Attention : événement annulé.")).toBeInTheDocument();
      post.mockResolvedValue({ data: { status: "authentic", ticket_type: "VIP" } });
      fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value: "tkt-7kq2m9xa" } });
      fireEvent.click(screen.getByRole("button", { name: "Vérifier le billet" }));
      await waitFor(() => expect(screen.queryByText(/Attention/)).not.toBeInTheDocument());
      expect(post).toHaveBeenLastCalledWith("events/manage/e1/verify/", { token: "tkt-7kq2m9xa" }, { timeout: 10_000 });
    });

    it("mode « vérifie seulement » : bandeau visible et un scan caméra n'appelle jamais check-in", async () => {
      class FakeDetector {
        detect = async () => [{ rawValue: TOKEN }];
      }
      (window as unknown as { BarcodeDetector: unknown }).BarcodeDetector = FakeDetector;
      Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: async () => ({ getTracks: () => [] }) } });
      Object.defineProperty(HTMLVideoElement.prototype, "readyState", { configurable: true, get: () => 4 });
      vi.spyOn(HTMLVideoElement.prototype, "play").mockResolvedValue(undefined);
      const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { status: "authentic", ticket_type: "VIP" } });
      try {
        render(
          <QueryClientProvider client={new QueryClient()}>
            <CheckInScanner eventId="e1" />
          </QueryClientProvider>,
        );
        fireEvent.click(screen.getByLabelText(/vérifie seulement le billet/));
        expect(screen.getByText("Mode vérification : l'entrée n'est PAS enregistrée.")).toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "Activer la caméra" }));
        expect(await screen.findByText("Billet authentique", {}, { timeout: 5000 })).toBeInTheDocument();
        expect(post).toHaveBeenCalledWith("events/manage/e1/verify/", { token: TOKEN }, { timeout: 10_000 });
        expect(post).not.toHaveBeenCalledWith("events/manage/e1/check-in/", expect.anything(), expect.anything());
      } finally {
        delete (window as unknown as { BarcodeDetector?: unknown }).BarcodeDetector;
        delete (HTMLVideoElement.prototype as unknown as { readyState?: unknown }).readyState;
      }
    });

    it("annulé et non reconnu", async () => {
      const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { status: "cancelled" } });
      verifyTicketWith(TOKEN);
      expect(await screen.findByText("Billet annulé")).toBeInTheDocument();
      post.mockResolvedValue({ data: { status: "not_recognized" } });
      fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value: TOKEN } });
      fireEvent.click(screen.getByRole("button", { name: "Vérifier le billet" }));
      expect(await screen.findByText("Billet non reconnu")).toBeInTheDocument();
      expect(screen.queryByText("Billet annulé")).not.toBeInTheDocument();
    });

    it("429 : délai avant nouvel essai", async () => {
      vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, response: { status: 429, data: {}, headers: { "retry-after": "30" } } });
      verifyTicketWith(TOKEN);
      expect(await screen.findByText("Trop de vérifications")).toBeInTheDocument();
      expect(screen.getByText(/30/)).toBeInTheDocument();
      fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value: TOKEN } });
      expect(screen.getByRole("button", { name: "Vérifier le billet" })).toBeDisabled();
    });

    it("boutons désactivés pendant l'envoi, aucune validation d'entrée", async () => {
      let release: (value: unknown) => void = () => {};
      vi.spyOn(apiClient, "post").mockReturnValue(new Promise((resolve) => (release = resolve)) as never);
      verifyTicketWith(TOKEN);
      fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value: TOKEN } });
      await waitFor(() => expect(screen.getByRole("button", { name: "Vérifier le billet" })).toBeDisabled());
      expect(screen.getByRole("button", { name: "Valider l'entrée" })).toBeDisabled();
      release({ data: { status: "authentic", ticket_type: "VIP" } });
      expect(await screen.findByText("Billet authentique")).toBeInTheDocument();
    });

    it("réseau coupé : message d'erreur, jamais « authentique »", async () => {
      vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true });
      verifyTicketWith(TOKEN);
      expect(await screen.findByText("Pas de réponse")).toBeInTheDocument();
      expect(screen.queryByText("Billet authentique")).not.toBeInTheDocument();
    });
  });
});

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { cleanup, configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import EventOrder from "@/pages/EventOrder";
import MyTickets from "@/pages/MyTickets";

/** Billets en PDF (ECA-05f, partie a). Réponses simulées d'après le contrat du plan ECA-05, §6.1. */

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const ORDER_ID = "3f2b8c1d-0000-4000-8000-000000000001";
const event = { id: "e1", title: "Concert Démo", status: "PUBLISHED", starts_at: "2027-01-20T18:00:00+01:00", ends_at: "2027-01-20T22:00:00+01:00", venue_name: "Salle Démo" };
const ticket = (id: string, over: Record<string, unknown> = {}) => ({
  id, code: `TKT-${id.toUpperCase()}`, status: "VALID", event, ticket_type: { id: "t1", name: "Standard" }, qr_token: `CPT1.${id}.signature`, issued_at: "2026-12-07T10:00:00+01:00", checked_in_at: null, ...over,
});
const used = (id: string) => ticket(id, { status: "USED", checked_in_at: "2027-01-20T18:05:00+01:00" });
const order = (tickets: unknown[], over: Record<string, unknown> = {}) => ({
  id: ORDER_ID, status: "CONFIRMED", status_reason: "", refund_requested: false, event, ticket_type: { id: "t1", name: "Standard" }, quantity: 2,
  unit_price: "0.00", total_amount: "0.00", currency: "USD", reserved_until: null, created_at: "2026-12-07T10:00:00+01:00", payment: null, tickets, ...over,
});

let online: boolean;
let answers: Record<string, unknown>;
let pdf: () => Promise<unknown>;
let get: ReturnType<typeof vi.spyOn>;
let click: ReturnType<typeof vi.spyOn>;
const saved: string[] = [];
beforeEach(() => {
  online = true;
  answers = {};
  saved.length = 0;
  pdf = async () => ({ data: new Blob(["%PDF-1.4"], { type: "application/pdf" }) });
  get = vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => (url.endsWith("/pdf/") ? pdf() : { data: answers[url] })) as never);
  click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download);
  });
  vi.spyOn(navigator, "onLine", "get").mockImplementation(() => online);
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
});
afterEach(() => {
  cleanup();
  onlineManager.setOnline(true); // l'essai hors ligne ne déborde pas sur les suivants
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const renderAt = (path: string, route: string, element: ReactNode) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
const openTickets = (tickets: unknown[]) => {
  answers["events/tickets/"] = { count: tickets.length, next: null, previous: null, results: tickets };
  renderAt("/events/tickets", "/events/tickets", <MyTickets />);
};
const openOrder = (value: unknown) => {
  answers[`events/orders/${ORDER_ID}/`] = value;
  renderAt(`/events/orders/${ORDER_ID}`, "/events/orders/:id", <EventOrder />);
};
/** Refus tel qu'axios le rend avec `responseType: "blob"` : le JSON du serveur est dans un Blob. */
const refuse = (status: number, body: unknown, headers = {}) => {
  const text = JSON.stringify(body);
  pdf = async () => {
    throw { isAxiosError: true, response: { status, data: Object.assign(new Blob([text]), { text: async () => text }), headers } };
  };
};
const REQUEST = { responseType: "blob", headers: { Accept: "application/pdf, application/json" } };

describe("billet", () => {
  it("valide : son PDF est demandé avec le jeton, sans profil ni adresse publique, et enregistré sous son code", async () => {
    openTickets([ticket("k1"), ticket("k2")]);
    const button = await screen.findByRole("button", { name: "Télécharger le PDF du billet TKT-K2" });
    expect(button).toHaveTextContent("Télécharger le PDF");
    fireEvent.click(button);
    await waitFor(() => expect(saved).toEqual(["billet-TKT-K2.pdf"]));
    expect(get).toHaveBeenLastCalledWith("events/tickets/k2/pdf/", REQUEST);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("utilisé ou annulé : aucun bouton", async () => {
    openTickets([used("k1"), ticket("k2", { status: "CANCELLED", qr_token: null })]);
    expect(await screen.findAllByRole("article")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Télécharger/ })).not.toBeInTheDocument();
  });

  it.each([
    [409, { detail: "x", code: "no_valid_ticket" }, {}, /Aucun billet valide à télécharger/],
    [404, { detail: "x", code: "not_found" }, {}, /Introuvable/],
    [429, { detail: "x", code: "throttled" }, { "retry-after": "120" }, /2 min|120/],
    [500, {}, {}, /Le service rencontre un problème/],
  ])("refus %i reçu en blob : message en français, rien n'est enregistré, le bouton reste utilisable", async (status, body, headers, message) => {
    refuse(status, body, headers);
    openTickets([ticket("k1")]);
    const button = await screen.findByRole("button", { name: /Télécharger le PDF/ });
    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(click).not.toHaveBeenCalled();
    expect(button).toBeEnabled();
    pdf = async () => ({ data: new Blob(["%PDF-1.4"]) });
    fireEvent.click(button);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("hors ligne : bouton désactivé avec un message ; un seul envoi pendant le téléchargement", async () => {
    let finish = (_: unknown) => {};
    pdf = () => new Promise((resolve) => (finish = resolve));
    openTickets([ticket("k1")]);
    const button = await screen.findByRole("button", { name: /Télécharger le PDF/ });
    fireEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    finish({ data: new Blob(["%PDF-1.4"]) });
    await waitFor(() => expect(button).toBeEnabled());
    online = false;
    fireEvent(window, new Event("offline"));
    expect(button).toBeDisabled();
    expect(screen.getByText("Connexion requise pour télécharger le PDF.")).toBeInTheDocument();
  });
});

describe("commande", () => {
  it("confirmée : tous les billets valides en un fichier ; le nombre annoncé ne compte pas les billets utilisés", async () => {
    openOrder(order([ticket("k1"), ticket("k2"), used("k3")]));
    fireEvent.click(await screen.findByRole("button", { name: "Télécharger mes 2 billets (PDF)" }));
    await waitFor(() => expect(saved).toEqual(["billets-3f2b8c1d.pdf"]));
    expect(get).toHaveBeenLastCalledWith(`events/orders/${ORDER_ID}/pdf/`, REQUEST);
  });

  it.each([
    ["sans billet valide", order([used("k1")])],
    ["en attente de paiement", order([], { status: "PENDING_PAYMENT", total_amount: "10.00" })],
  ])("%s : aucun bouton", async (_name, value) => {
    openOrder(value);
    expect(await screen.findByRole("heading", { level: 1, name: "Concert Démo" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Télécharger/ })).not.toBeInTheDocument();
  });
});

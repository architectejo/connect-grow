import type { ReactNode } from "react";
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { ManagedEvent } from "@/api/types";
import EventCheckIn from "@/pages/EventCheckIn";
import MyCheckIns from "@/pages/MyCheckIns";
import { EventStaffPanel } from "./EventStaffPanel";

// ECA-06-S4-F : équipe de contrôle, « Mes contrôles » et écran de contrôle d'une personne désignée

const state = vi.hoisted(() => ({ active: {} as Record<string, unknown> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active, unavailable: [] }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const TOKEN = "CPT1.0123456789abcdef0123456789abcdef.AbCdEfGhIjKlMnOpQrStUvWxYz012345";
const apiError = (status: number, data: Record<string, unknown> = {}) => ({ isAxiosError: true, response: { status, data, headers: {} } });
const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });

const PERSONAL = { type: "USER", id: "u1", name: "Rose", confirmed: true, capabilities: [], restrictedCapabilities: [] };
const ADMIN = { type: "ORGANIZATION", id: "o1", name: "Démo Scène", confirmed: true, capabilities: ["event.view_internal", "event.manage_staff"], restrictedCapabilities: [] };

const ref = (over = {}) => ({
  id: "e1", title: "Concert Démo", status: "PUBLISHED", starts_at: "2030-12-20T18:00:00+01:00", ends_at: "2030-12-20T22:00:00+01:00",
  venue_name: "Salle Démo", ...over,
});
const managed = (over = {}) => ({ ...ref(), organizer: { type: "ORGANIZATION", id: "o1", display_name: "Démo Scène", photo: null }, ...over }) as unknown as ManagedEvent;
const assignment = { id: "a1", membership_id: "m1", display_name: "Marie K.", role: "MEMBER", joined_at: "2026-11-09T10:00:00+01:00", assigned_at: "2026-12-12T10:00:00+01:00" };
const info = (over = {}) => ({ event: ref(), check_in_opens_at: "2026-01-01T00:00:00+01:00", checked_in: 3, ...over });

let answers: Record<string, unknown>;
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  state.active = { ...PERSONAL };
  answers = {};
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (!(url in answers)) throw new Error(`Appel inattendu : ${url}`);
    const answer = answers[url];
    if (answer && typeof answer === "object" && "isAxiosError" in answer) throw answer;
    return { data: answer };
  }) as never);
});
afterEach(() => {
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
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

describe("panneau « Équipe de contrôle »", () => {
  const open = (event = managed()) => renderAt("/", "/", <EventStaffPanel event={event} />);

  it("sans la capacité : rien, aucune requête", () => {
    state.active = { ...ADMIN, capabilities: ["event.view_internal"] };
    open();
    expect(screen.queryByText("Équipe de contrôle")).not.toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalled();
  });

  it("liste les désignés et dit que la désignation survit à un changement de rôle", async () => {
    state.active = { ...ADMIN };
    answers["events/manage/e1/staff/"] = page([assignment]);
    open();
    expect(await screen.findByText("Marie K.")).toBeInTheDocument();
    expect(screen.getByText(/redevenue Membre, elle retrouve ou garde le contrôle/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retirer Marie K. du contrôle" })).toBeEnabled();
  });

  it("changements d'équipe bloqués : liste et « Retirer » présents, « Désigner » absent", async () => {
    state.active = { ...ADMIN, capabilities: [], restrictedCapabilities: ["event.manage_staff"] };
    answers["events/manage/e1/staff/"] = page([assignment]);
    open();
    expect(await screen.findByRole("button", { name: "Retirer Marie K. du contrôle" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Désigner un membre" })).not.toBeInTheDocument();
  });

  it("événement terminé : plus de désignation ni de message à envoyer", async () => {
    state.active = { ...ADMIN };
    answers["events/manage/e1/staff/"] = page([assignment]);
    open(managed({ ends_at: "2020-01-01T00:00:00+01:00" }));
    expect(await screen.findByText("Marie K.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Désigner un membre" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copier le message" })).not.toBeInTheDocument();
  });

  it("erreur : « Réessayer »", async () => {
    state.active = { ...ADMIN };
    answers["events/manage/e1/staff/"] = apiError(500);
    open();
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });

  it("plafond atteint : le nombre vient du serveur et « Désigner » se bloque", async () => {
    state.active = { ...ADMIN };
    answers["events/manage/e1/staff/"] = page([]);
    answers["accounts/organizations/o1/members/"] = page([{ membership_id: "m2", display_name: "Jean P.", role: "MEMBER", joined_at: "2026-11-09T10:00:00+01:00", is_self: false }]);
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(409, { code: "event_staff_limit_reached", limit: 20 }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Désigner un membre" }));
    fireEvent.click(await screen.findByRole("radio", { name: /Jean P\./ }));
    fireEvent.click(screen.getByRole("button", { name: "Désigner" }));
    expect(await screen.findByText(/20 personnes sont déjà désignées/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Désigner" })).toBeDisabled();
  });
});

describe("« Mes contrôles »", () => {
  const open = () => renderAt("/events/check-ins", "/events/check-ins", <MyCheckIns />);

  it("liste un événement, même terminé, avec le lien vers le contrôle", async () => {
    answers["events/my-check-ins/"] = page([
      { event: ref({ ends_at: "2020-01-01T00:00:00+01:00", starts_at: "2019-12-31T20:00:00+01:00" }), organizer: { id: "o1", display_name: "Démo Scène" }, check_in_opens_at: "2019-12-31T18:00:00+01:00" },
    ]);
    open();
    expect(await screen.findByRole("link", { name: "Contrôler les entrées de « Concert Démo »" })).toHaveAttribute("href", "/events/manage/e1/scan");
    expect(screen.getByText(/Vous pouvez encore contrôler les entrées/)).toBeInTheDocument();
  });

  it("vide : message et « Actualiser »", async () => {
    answers["events/my-check-ins/"] = page([]);
    open();
    expect(await screen.findByText("Aucun contrôle à venir")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Actualiser" })).toBeInTheDocument();
  });

  it("hors ligne sans données : jamais « aucun contrôle »", () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    onlineManager.setOnline(false);
    open();
    expect(screen.getByText("Reconnectez-vous pour voir vos contrôles.")).toBeInTheDocument();
    expect(screen.queryByText("Aucun contrôle à venir")).not.toBeInTheDocument();
  });
});

describe("écran de contrôle d'une personne désignée", () => {
  const open = () => renderAt("/events/manage/e1/scan", "/events/manage/:id/scan", <EventCheckIn />);
  const submit = async () => {
    fireEvent.change(await screen.findByLabelText("Contenu du QR code"), { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole("button", { name: "Valider l'entrée" }));
  };

  it("sous le profil personnel : ni bilan ni fiche gérée, et le compteur avance", async () => {
    answers["events/manage/e1/check-in/"] = info();
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: { result: "accepted", ticket: { code: "TKT-1", ticket_type: "VIP", status: "USED", checked_in_at: "2026-12-20T18:05:00+01:00" } } });
    open();
    expect(await screen.findByText("3 entrées enregistrées")).toBeInTheDocument();
    await submit();
    expect(await screen.findByText("4 entrées enregistrées")).toBeInTheDocument();
    // Le faux `get` refuse toute autre adresse : ni `summary/` ni `manage/e1/`
    expect(vi.mocked(apiClient.get).mock.calls.map(([url]) => url)).toEqual(["events/manage/e1/check-in/"]);
  });

  it("désignation éteinte après la fin : « introuvable » explique le délai", async () => {
    answers["events/manage/e1/check-in/"] = apiError(404);
    open();
    expect(await screen.findByText("Contrôle introuvable")).toBeInTheDocument();
    expect(screen.getByText(/Une désignation prend fin quelques heures après la fin/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Contenu du QR code")).not.toBeInTheDocument();
  });

  it("404 au scan : accès perdu, scanner démonté, billet non validé", async () => {
    answers["events/manage/e1/check-in/"] = info();
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(404));
    open();
    await submit();
    expect(await screen.findByText("Vous n'avez plus accès à ce contrôle")).toBeInTheDocument();
    expect(screen.getByText("Le dernier billet n'a pas été validé.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Contenu du QR code")).not.toBeInTheDocument();
  });

  it("fonction coupée : le scanner reste et la vérification reste possible", async () => {
    answers["events/manage/e1/check-in/"] = info();
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(403, { code: "feature_disabled" }));
    open();
    await submit();
    expect(await screen.findByText("Fonction momentanément coupée")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Contenu du QR code"), { target: { value: TOKEN } });
    expect(screen.getByRole("button", { name: "Vérifier le billet" })).toBeEnabled();
  });

  it("réponse perdue puis « déjà utilisé » : le doute est signalé", async () => {
    answers["events/manage/e1/check-in/"] = info();
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce({ isAxiosError: true });
    post.mockRejectedValueOnce(apiError(409, { code: "ticket_already_used", ticket_code: "TKT-1", ticket_type: "VIP", first_scanned_at: "2026-12-20T18:05:00+01:00" }));
    open();
    await submit();
    expect(await screen.findByText("Pas de réponse")).toBeInTheDocument();
    await submit();
    expect(await screen.findByText(/Un envoi précédent de ce billet est resté sans réponse/)).toBeInTheDocument();
    expect(screen.queryByText("Entrée valide")).not.toBeInTheDocument();
  });

  it("hors ligne pendant le contrôle : bande d'information, aucun envoi possible", async () => {
    answers["events/manage/e1/check-in/"] = info();
    const post = vi.spyOn(apiClient, "post");
    open();
    fireEvent.change(await screen.findByLabelText("Contenu du QR code"), { target: { value: TOKEN } });
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    act(() => void window.dispatchEvent(new Event("offline")));
    expect(screen.getByText(/aucun billet ne peut être validé/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Valider l'entrée" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Vérifier le billet" })).toBeDisabled();
    expect(post).not.toHaveBeenCalled();
    act(() => void window.dispatchEvent(new Event("online")));
  });

  it("événement annulé : pas de scanner", async () => {
    answers["events/manage/e1/check-in/"] = info({ event: ref({ status: "CANCELLED" }) });
    open();
    expect(await screen.findByText(/Les billets ne donnent plus accès/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByLabelText("Contenu du QR code")).not.toBeInTheDocument());
  });
});

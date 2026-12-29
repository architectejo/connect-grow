import type { ReactNode } from "react";
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { ManagedEvent } from "@/api/types";
import EventsTrash from "@/pages/EventsTrash";
import { EventActions } from "./EventActions";

const state = vi.hoisted(() => ({
  active: { type: "ORGANIZATION", id: "o1", name: "Démo Scène", role: "OWNER", confirmed: true, capabilities: [] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const ALL = ["event.view_internal", "event.publish", "event.edit", "event.cancel", "event.delete"];
const managed = (over: Partial<ManagedEvent> = {}) =>
  ({
    id: "e1", title: "Concert Démo", status: "DRAFT",
    starts_at: "2099-12-20T18:00:00+01:00", ends_at: "2099-12-20T22:00:00+01:00",
    city: { id: "c1", name: "Kinshasa" }, commune: null, venue_name: "Salle Démo", image: null, category: null,
    published_at: null, cancelled_at: null, deleted_at: "2026-12-01T10:00:00+01:00", purge_at: "2026-12-31T10:00:00+01:00",
    ticket_types: [], ...over,
  }) as unknown as ManagedEvent;

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const refusal = (status: number, code: string) => ({ isAxiosError: true, response: { status, data: { detail: "Refus.", code }, headers: {} } });

let trashed: ManagedEvent[] | Error;
beforeEach(() => {
  state.active = { ...state.active, capabilities: ALL };
  trashed = [];
  vi.spyOn(apiClient, "get").mockImplementation((async () => {
    if (trashed instanceof Error) throw trashed;
    return { data: page(trashed) };
  }) as never);
});
afterEach(() => {
  vi.restoreAllMocks();
  onlineManager.setOnline(true);
});

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const renderAt = (element: ReactNode) =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/" element={element} />
          <Route path="*" element={<p>ailleurs</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe("corbeille des événements : liste", () => {
  it("brouillon : dates, restauration et suppression définitive avec confirmation", async () => {
    trashed = [managed()];
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: undefined });
    renderAt(<EventsTrash />);
    expect(await screen.findByText(/Mis à la corbeille le 1 décembre 2026/)).toBeInTheDocument();
    expect(screen.getByText("Suppression définitive automatique à partir du 31 décembre 2026.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Restaurer « Concert Démo »" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Supprimer définitivement « Concert Démo »" }));
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Supprimer définitivement" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("events/manage/e1/delete/", { confirm: true }));
  });

  it("déjà publié : pas de suppression définitive, l'explication à la place ; la restauration reste", async () => {
    trashed = [managed({ status: "PUBLISHED", published_at: "2026-11-01T10:00:00+01:00" })];
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: managed({ status: "PUBLISHED" }) });
    renderAt(<EventsTrash />);
    expect(await screen.findByText(/a déjà été publié/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Supprimer définitivement/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Restaurer « Concert Démo »" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("events/manage/e1/restore/"));
  });

  it("publié et terminé, ou sans droit de publier : pas de restauration, et la raison est dite", async () => {
    state.active = { ...state.active, capabilities: ["event.view_internal", "event.delete"] };
    trashed = [
      managed({ status: "PUBLISHED", published_at: "2020-01-01T10:00:00+01:00", ends_at: "2020-02-01T22:00:00+01:00" }),
      managed({ id: "e2", status: "POSTPONED", published_at: "2026-11-01T10:00:00+01:00" }),
    ];
    renderAt(<EventsTrash />);
    expect(await screen.findByText(/est terminé : il ne peut plus être remis en ligne/)).toBeInTheDocument();
    expect(screen.getByText(/demande le droit de publier/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restaurer/ })).not.toBeInTheDocument();
  });

  it("refus de restaurer : message d'après le code", async () => {
    trashed = [managed()];
    vi.spyOn(apiClient, "post").mockRejectedValue(refusal(409, "event_not_in_trash"));
    renderAt(<EventsTrash />);
    fireEvent.click(await screen.findByRole("button", { name: "Restaurer « Concert Démo »" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("n'est plus dans la corbeille");
  });

  it("lecture seule : aucun bouton d'écriture", async () => {
    state.active = { ...state.active, capabilities: ["event.view_internal"] };
    trashed = [managed()];
    renderAt(<EventsTrash />);
    expect(await screen.findByText("Concert Démo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restaurer|Supprimer/ })).not.toBeInTheDocument();
  });

  it("vide", async () => {
    renderAt(<EventsTrash />);
    expect(await screen.findByText("La corbeille est vide")).toBeInTheDocument();
  });

  it("erreur : « Réessayer »", async () => {
    trashed = new Error("500");
    renderAt(<EventsTrash />);
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });

  it("hors ligne sans rien en mémoire : une erreur, jamais « corbeille vide »", async () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    onlineManager.setOnline(false);
    const { unmount } = renderAt(<EventsTrash />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Connexion perdue");
    expect(screen.queryByText("La corbeille est vide")).not.toBeInTheDocument();
    unmount(); // sinon le retour du réseau, après le test, relirait sans simulation
  });
});

describe("après une écriture, fermeture et focus", () => {
  const title = () => screen.getByRole("heading", { level: 1 });
  /** La première lecture répond, les suivantes échouent. */
  const readsOnce = (first: unknown) =>
    vi.mocked(apiClient.get).mockReset().mockImplementationOnce((async () => ({ data: first })) as never).mockRejectedValue(new Error("500"));

  it("restauration puis relecture en échec : la ligne part, les autres restent, le focus va au titre", async () => {
    readsOnce(page([managed(), managed({ id: "e2", title: "Salon Démo" })]));
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: managed() });
    renderAt(<EventsTrash />);
    const restore = await screen.findByRole("button", { name: "Restaurer « Concert Démo »" });
    restore.focus();
    fireEvent.click(restore);
    expect(await screen.findByRole("alert")).toHaveTextContent("puis réessayez");
    expect(screen.queryByText("Concert Démo")).not.toBeInTheDocument();
    expect(screen.getByText("Salon Démo")).toBeInTheDocument();
    await waitFor(() => expect(title()).toHaveFocus());
  });

  it("suppression puis relecture en échec : confirmation fermée, ligne partie, focus au titre", async () => {
    readsOnce(page([managed()]));
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: undefined });
    renderAt(<EventsTrash />);
    fireEvent.click(await screen.findByRole("button", { name: "Supprimer définitivement « Concert Démo »" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Supprimer définitivement" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(screen.queryByText("Concert Démo")).not.toBeInTheDocument());
    await waitFor(() => expect(title()).toHaveFocus());
  });

  it("« Voir plus » en échec : la liste déjà lue reste", async () => {
    readsOnce({ ...page([managed()]), count: 2, next: "suite" });
    renderAt(<EventsTrash />);
    fireEvent.click(await screen.findByRole("button", { name: "Voir plus" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("puis réessayez");
    expect(screen.getByText("Concert Démo")).toBeInTheDocument();
  });

  it("Échap ignoré pendant la suppression, le refus reste lisible ; puis fermeture et focus au bouton", async () => {
    trashed = [managed()];
    let refuse: (reason: unknown) => void = () => undefined;
    vi.spyOn(apiClient, "post").mockImplementation((() => new Promise((_resolve, reject) => (refuse = reject))) as never);
    renderAt(<EventsTrash />);
    const open = await screen.findByRole("button", { name: "Supprimer définitivement « Concert Démo »" });
    fireEvent.click(open);
    const dialog = await screen.findByRole("alertdialog");
    const confirm = within(dialog).getByRole("button", { name: "Supprimer définitivement" });
    fireEvent.click(confirm);
    await waitFor(() => expect(confirm).toBeDisabled());
    fireEvent.keyDown(dialog, { key: "Escape" });
    refuse(refusal(409, "event_was_published"));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("a déjà été publié");
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(open).toHaveFocus());
  });

  it("Échap ignoré pendant la mise à la corbeille : le retour à la liste se fait", async () => {
    let accept: (value: unknown) => void = () => undefined;
    vi.spyOn(apiClient, "post").mockImplementation((() => new Promise((resolve) => (accept = resolve))) as never);
    renderAt(<EventActions event={managed({ deleted_at: null, purge_at: null })} />);
    fireEvent.click(screen.getByRole("button", { name: "Mettre à la corbeille" }));
    const dialog = await screen.findByRole("alertdialog");
    const confirm = within(dialog).getByRole("button", { name: "Mettre à la corbeille" });
    fireEvent.click(confirm);
    await waitFor(() => expect(confirm).toBeDisabled());
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    accept({ data: managed() });
    expect(await screen.findByText("ailleurs")).toBeInTheDocument();
  });

  it("« Garder l'événement » rend le focus au bouton ; vers l'annulation, il reste dans la fenêtre ouverte", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(refusal(409, "event_has_orders"));
    renderAt(<EventActions event={managed({ status: "PUBLISHED", published_at: "2026-11-01T10:00:00+01:00" })} />);
    const open = screen.getByRole("button", { name: "Mettre à la corbeille" });
    fireEvent.click(open);
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Garder l'événement" }));
    await waitFor(() => expect(open).toHaveFocus());

    fireEvent.click(open);
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Mettre à la corbeille" }));
    fireEvent.click(await within(dialog).findByRole("button", { name: "Annuler l'événement" }));
    expect(await screen.findByText("Annuler cet événement ?")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 20)); // le focus de fermeture est rendu après un tour de boucle
    expect(screen.getByRole("alertdialog")).toContainElement(document.activeElement as HTMLElement);
  });

  it("sans droit de publier : averti avant de mettre à la corbeille un événement en ligne", async () => {
    state.active = { ...state.active, capabilities: ["event.view_internal", "event.delete"] };
    renderAt(<EventActions event={managed({ status: "PUBLISHED", published_at: "2026-11-01T10:00:00+01:00" })} />);
    fireEvent.click(screen.getByRole("button", { name: "Mettre à la corbeille" }));
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("demande le droit de publier");
  });

  it("hors ligne : la raison est écrite là où un bouton est désactivé", async () => {
    trashed = [managed()];
    const { unmount } = renderAt(<EventsTrash />);
    const restore = await screen.findByRole("button", { name: "Restaurer « Concert Démo »" });
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    fireEvent(window, new Event("offline"));
    await waitFor(() => expect(restore).toBeDisabled());
    expect(screen.getByText("Reconnectez-vous pour effectuer cette action.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Supprimer définitivement « Concert Démo »" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByRole("button", { name: "Supprimer définitivement" })).toBeDisabled();
    expect(dialog).toHaveTextContent("Reconnectez-vous pour effectuer cette action.");
    unmount(); // sinon le retour du réseau, après le test, relirait sans simulation
  });
});

describe("mettre à la corbeille", () => {
  const open = () => {
    fireEvent.click(screen.getByRole("button", { name: "Mettre à la corbeille" }));
    return screen.findByRole("alertdialog");
  };
  const confirm = async () => fireEvent.click(within(await open()).getByRole("button", { name: "Mettre à la corbeille" }));
  const published = { status: "PUBLISHED", published_at: "2026-11-01T10:00:00+01:00", deleted_at: null, purge_at: null } as const;

  it("sans la capacité event.delete : pas de bouton", () => {
    state.active = { ...state.active, capabilities: ["event.view_internal", "event.edit"] };
    renderAt(<EventActions event={managed()} />);
    expect(screen.queryByRole("button", { name: "Mettre à la corbeille" })).not.toBeInTheDocument();
  });

  it("après confirmation : envoi puis retour à la liste", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: managed() });
    renderAt(<EventActions event={managed({ deleted_at: null, purge_at: null })} />);
    await confirm();
    expect(await screen.findByText("ailleurs")).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("events/manage/e1/trash/");
  });

  it("commandes existantes et annulation encore possible : l'annulation est proposée", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(refusal(409, "event_has_orders"));
    renderAt(<EventActions event={managed(published)} />);
    await confirm();
    fireEvent.click(await screen.findByRole("button", { name: "Annuler l'événement" }));
    expect(await screen.findByText("Annuler cet événement ?")).toBeInTheDocument();
  });

  it("commandes existantes sur un événement terminé : l'annulation n'est pas proposée", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(refusal(409, "event_has_orders"));
    renderAt(<EventActions event={managed({ ...published, ends_at: "2020-02-01T22:00:00+01:00" })} />);
    const dialog = await open();
    expect(dialog).toHaveTextContent("il ne pourra plus être restauré");
    fireEvent.click(within(dialog).getByRole("button", { name: "Mettre à la corbeille" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("a déjà reçu des commandes");
    expect(within(dialog).queryByRole("button", { name: "Annuler l'événement" })).not.toBeInTheDocument();
  });
});

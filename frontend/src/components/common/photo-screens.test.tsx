import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { compressImage } from "@/lib/image";
import { ImageWithFallback } from "@/components/common/ImageWithFallback";
import { EventCardItem } from "@/components/events/EventCardItem";
import { CampaignCardItem } from "@/components/giving/CampaignCardItem";
import CampaignDetailPage from "@/pages/CampaignDetail";
import CampaignEditor from "@/pages/CampaignEditor";
import EventDetailPage from "@/pages/EventDetail";
import EventEditor from "@/pages/EventEditor";

/** Photo d'un événement et d'une campagne (ECA-11-S0, écrans). Réponses simulées d'après DEMO-D §6 et DEMO-H §A6. */

const state = vi.hoisted(() => ({
  active: { type: "ORGANIZATION", id: "o1", name: "ONG Exemple Avenir", role: "OWNER", orgType: "ONG", confirmed: true, capabilities: [] as string[], restrictedCapabilities: [] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
const LIGHT = new File(["léger"], "photo.webp", { type: "image/webp" });
vi.mock("@/lib/image", async (original) => ({ ...(await original<typeof import("@/lib/image")>()), compressImage: vi.fn(async () => LIGHT) }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const PHOTO = "https://api.example.test/media/a.webp";
const NEW_PHOTO = "https://api.example.test/media/b.webp";
const CHOSEN = new File(["lourd"], "vacances.jpg", { type: "image/jpeg" });

const eventCard = (over: Record<string, unknown> = {}) => ({
  id: "x1", title: "Concert Démo", status: "PUBLISHED", starts_at: "2027-01-20T18:00:00+01:00", ends_at: "2027-01-20T22:00:00+01:00",
  city: { id: "c1", name: "Kinshasa" }, commune: null, venue_name: "Salle Démo", image: PHOTO, category: null,
  organizer: { type: "ORGANIZATION", id: "o1", display_name: "ONG Exemple Avenir", photo: null }, is_free: true, price_from: [], sold_out: false, ...over,
});
const eventDetail = (over: Record<string, unknown> = {}) => ({
  ...eventCard(), description: "Une grande soirée.", address: "", previous_starts_at: null, cancellation_message: "", ticketing_available: true, ticket_types: [],
  published_at: null, cancelled_at: null, ...over,
});
const campaignCard = (over: Record<string, unknown> = {}) => ({
  id: "x1", title: "Des livres pour Makala", status: "ACTIVE", image: PHOTO, organization: { id: "o1", display_name: "ONG Exemple Avenir", photo: null },
  goal_amount: "2000.00", currency: "USD", collected_amount: "355.00", donations_count: 14, progress_percent: 17,
  starts_at: null, ends_at: "2099-02-28T23:59:00+01:00", donations_open: true, ...over,
});
const campaignDetail = (over: Record<string, unknown> = {}) => ({
  ...campaignCard(), description: "Une bibliothèque de quartier.", funds_use: "Achat de livres.", closed_at: null,
  donation: { open: false, closed_reason: "ended", min_amount: "1.00", max_amount: "5000.00", suggested_amounts: [] },
  donations_enabled: true, status_reason: "", published_at: null, suspended_at: null, pending_donations: 0, anonymous_donations_count: 0, ...over,
});

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const refusal = (status: number, data: Record<string, unknown>) => ({ isAxiosError: true, response: { status, data, headers: {} } });
const networkFailure = { isAxiosError: true, code: "ERR_NETWORK", message: "Network Error" };

let answers: Record<string, unknown>;
beforeEach(() => {
  state.active.capabilities = [
    "event.view_internal", "event.edit", "event.publish", "event.cancel",
    "campaign.view_internal", "campaign.publish", "campaign.edit", "campaign.withdraw", "campaign.view_donors",
  ];
  answers = {
    "marketplace/cities/": [{ id: "c1", name: "Kinshasa", communes: [] }],
    "events/manage/x1/summary/": { event_id: "x1", ticket_types: [], totals: { issued: 0, checked_in: 0, attendance_rate: 0 }, revenue: null },
  };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => ({ data: answers[url] ?? page([]) })) as never);
  let count = 0;
  URL.createObjectURL = vi.fn(() => `blob:apercu-${++count}`);
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => {
  cleanup(); // écran démonté d'abord : le retour du réseau relancerait ses lectures, sans réponse simulée
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

let client: QueryClient;
const renderAt = (path: string, route: string, element: ReactNode) => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={client}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
};
const goOffline = () =>
  act(() => {
    onlineManager.setOnline(false);
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    window.dispatchEvent(new Event("offline"));
  });
const OFFLINE = "Reconnectez-vous pour effectuer cette action.";

const kinds = {
  événement: { url: "events/manage/x1/", detail: eventDetail, open: () => renderAt("/events/manage/x1", "/events/manage/:id", <EventEditor />) },
  campagne: { url: "campaigns/manage/x1/", detail: campaignDetail, open: () => renderAt("/campaigns/manage/x1", "/campaigns/manage/:id", <CampaignEditor />) },
};
type Kind = keyof typeof kinds;
const both: Kind[] = ["événement", "campagne"];

/** Ouvre l'écran de gestion ; `patch` répond comme le serveur, et la relecture qui suit voit le même état. */
const openEditor = async (kind: Kind, over: Record<string, unknown> = {}) => {
  const { url, detail, open } = kinds[kind];
  answers[url] = detail(over);
  open();
  await screen.findByRole("heading", { level: 1 });
  return { url, detail };
};
const patchAnswers = (url: string, value: unknown) =>
  vi.spyOn(apiClient, "patch").mockImplementation((async () => {
    answers[url] = value;
    return { data: value };
  }) as never);

const input = () => screen.getByLabelText<HTMLInputElement>("Photo (facultative)");
const removeButton = () => screen.getByRole("button", { name: "Retirer la photo" });
const choose = (file: File) => fireEvent.change(input(), { target: { files: [file] } });
const save = () => fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));

describe.each(both)("photo, formulaire : %s", (kind) => {
  it("retrait : confirmé avant l'envoi, seul dans la demande, aperçu mis à jour, saisie en cours gardée", async () => {
    const { url, detail } = await openEditor(kind);
    const patch = patchAnswers(url, detail({ image: null }));
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Texte en cours, pas encore enregistré." } });
    expect(screen.getByRole("img", { name: "Photo actuelle" })).toHaveAttribute("src", PHOTO);

    fireEvent.click(removeButton());
    const dialog = await screen.findByRole("alertdialog", { name: "Retirer cette photo ?" });
    expect(dialog).toHaveAccessibleDescription(expect.stringContaining("définitivement"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Garder la photo" }));
    await waitFor(() => expect(removeButton()).toHaveFocus());
    expect(patch).not.toHaveBeenCalled();

    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith(url, { image: null }));
    expect(await screen.findByText("Photo retirée.")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Photo actuelle" })).not.toBeInTheDocument();
    expect(screen.getByText("Aucune photo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retirer la photo" })).not.toBeInTheDocument();
    await waitFor(() => expect(input()).toHaveFocus());
    expect(screen.getByLabelText("Description")).toHaveValue("Texte en cours, pas encore enregistré.");
    expect(patch).toHaveBeenCalledTimes(1);
  });

  it("photo tout juste choisie : le choix s'annule sans demande et la photo enregistrée revient", async () => {
    const { url, detail } = await openEditor(kind);
    const patch = patchAnswers(url, detail());
    choose(CHOSEN);
    expect(await screen.findByRole("img", { name: "Photo choisie" })).toHaveAttribute("src", expect.stringMatching(/^blob:/));
    expect(screen.getByText(/pas encore enregistrée\. Elle remplacera la photo actuelle/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retirer la photo" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Annuler ce choix" }));
    expect(screen.getByRole("img", { name: "Photo actuelle" })).toHaveAttribute("src", PHOTO);
    expect(input()).toHaveFocus();
    expect(patch).not.toHaveBeenCalled();
    save();
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0][1]).not.toHaveProperty("image");
  });

  it("photo enregistrée : version allégée envoyée une seule fois, puis affichée comme photo actuelle", async () => {
    const { url, detail } = await openEditor(kind, { image: null });
    const patch = patchAnswers(url, detail({ image: NEW_PHOTO }));
    choose(CHOSEN);
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenLastCalledWith(LIGHT));
    save();
    expect(await screen.findByRole("img", { name: "Photo actuelle" })).toHaveAttribute("src", NEW_PHOTO);
    expect((patch.mock.calls[0][1] as FormData).get("image")).toHaveProperty("name", "photo.webp");
    expect(screen.queryByRole("button", { name: "Annuler ce choix" })).not.toBeInTheDocument();
    save();
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    expect(patch.mock.calls[1][1]).not.toBeInstanceOf(FormData);
  });

  it("photo refusée : erreur sur le champ avec focus, sans doublon en bas, effacée au nouveau choix", async () => {
    await openEditor(kind);
    vi.spyOn(apiClient, "patch").mockRejectedValue(refusal(400, { image: ["Fichier image invalide."] }));
    choose(CHOSEN);
    await waitFor(() => expect(screen.getByRole("button", { name: "Enregistrer" })).toBeEnabled());
    save();
    expect(await screen.findByText(/Cette photo est refusée/)).toBeInTheDocument();
    expect(input()).toBeInvalid();
    expect(input()).toHaveFocus();
    expect(input()).toHaveAccessibleDescription(expect.stringContaining("Cette photo est refusée"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    choose(new File(["autre"], "autre.png", { type: "image/png" }));
    expect(screen.queryByText(/Cette photo est refusée/)).not.toBeInTheDocument();
  });

  it("coupure pendant le retrait : la photo reste, l'erreur est sur le champ et le retrait peut être retenté", async () => {
    await openEditor(kind);
    vi.spyOn(apiClient, "patch").mockRejectedValue(networkFailure);
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).not.toMatch(/paiement/);
    await waitFor(() => expect(removeButton()).toHaveFocus());
    expect(removeButton()).toHaveAccessibleDescription(alert.textContent ?? "");
    expect(screen.getByRole("img", { name: "Photo actuelle" })).toBeInTheDocument();
  });

  it("réponse perdue alors que la photo est bien retirée : la relecture le montre, sans erreur qui reste", async () => {
    const { url, detail } = await openEditor(kind);
    const patch = vi.spyOn(apiClient, "patch").mockImplementation((async () => {
      answers[url] = detail({ image: null });
      throw networkFailure;
    }) as never);
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    expect(await screen.findByText("Aucune photo")).toBeInTheDocument();
    expect(patch).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("hors ligne : le retrait attend le réseau", async () => {
    await openEditor(kind);
    goOffline();
    await waitFor(() => expect(removeButton()).toBeDisabled());
  });

  it("réseau coupé pendant la confirmation : elle le dit et ne s'envoie pas", async () => {
    await openEditor(kind);
    fireEvent.click(removeButton());
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).queryByText(OFFLINE)).not.toBeInTheDocument();
    goOffline();
    expect(within(dialog).getByText(OFFLINE)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Retirer définitivement" })).toBeDisabled();
  });

  it.each(["refusé", "réussi"])("retrait %s puis relecture en échec : le formulaire et la saisie restent", async (result) => {
    const { detail } = await openEditor(kind);
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Texte en cours, pas encore enregistré." } });
    vi.spyOn(apiClient, "patch").mockImplementation((async () => {
      vi.mocked(apiClient.get).mockRejectedValue(networkFailure);
      if (result === "refusé") throw networkFailure;
      return { data: detail({ image: null }) };
    }) as never);
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    const reread = () => client.getQueryCache().find({ queryKey: [kind === "campagne" ? "campaigns" : "events", "manage", "detail", "x1"] });
    await waitFor(() => expect(reread()?.state.status).toBe("error"));
    expect(screen.getByLabelText("Description")).toHaveValue("Texte en cours, pas encore enregistré.");
    if (result === "refusé") expect(await screen.findByRole("alert")).toBeInTheDocument();
    else expect(screen.getByText("Photo retirée.")).toBeInTheDocument();
  });

  it("retrait refusé puis autre photo choisie : l'erreur disparaît et ne revient pas si le choix est annulé", async () => {
    await openEditor(kind);
    vi.spyOn(apiClient, "patch").mockRejectedValue(networkFailure);
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    await screen.findByRole("alert");
    choose(CHOSEN);
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Annuler ce choix" }));
    expect(removeButton()).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("photo en préparation : l'enregistrement attend la version allégée, ou l'annulation du choix", async () => {
    const { url, detail } = await openEditor(kind);
    const patch = patchAnswers(url, detail());
    const saveButton = screen.getByRole("button", { name: "Enregistrer" });
    let finish = (_: File) => {};
    const slow = () => new Promise<File>((resolve) => (finish = resolve));

    vi.mocked(compressImage).mockImplementationOnce(slow);
    choose(CHOSEN);
    expect(await screen.findByText("Préparation de la photo…")).toBeInTheDocument();
    expect(saveButton).toBeDisabled();
    fireEvent.submit(saveButton.closest("form") as HTMLFormElement);
    fireEvent.click(screen.getByRole("button", { name: "Annuler ce choix" }));
    expect(saveButton).toBeEnabled();
    await act(async () => finish(LIGHT)); // fin tardive : le choix annulé ne revient pas
    expect(screen.queryByRole("button", { name: "Annuler ce choix" })).not.toBeInTheDocument();
    expect(patch).not.toHaveBeenCalled();

    vi.mocked(compressImage).mockImplementationOnce(slow);
    choose(CHOSEN);
    expect(saveButton).toBeDisabled();
    await act(async () => finish(LIGHT));
    expect(saveButton).toBeEnabled();
    save();
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect((patch.mock.calls[0][1] as FormData).get("image")).toHaveProperty("name", "photo.webp");
  });
});

describe("fiche qui ne se modifie plus", () => {
  it("événement annulé : la photo se retire encore, rien d'autre ne se choisit", async () => {
    const { url, detail } = await openEditor("événement", { status: "CANCELLED" });
    const patch = patchAnswers(url, detail({ status: "CANCELLED", image: null }));
    expect(screen.getByText("Sa photo peut encore être retirée de la fiche.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Photo (facultative)")).not.toBeInTheDocument();
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith(url, { image: null }));
    await waitFor(() => expect(screen.getByText("Photo retirée.")).toHaveFocus());
  });

  it("événement annulé, rôle sans droit de modifier : aucun retrait proposé", async () => {
    state.active.capabilities = ["event.view_internal"];
    await openEditor("événement", { status: "CANCELLED" });
    expect(screen.queryByRole("button", { name: "Retirer la photo" })).not.toBeInTheDocument();
  });

  it.each([
    ["événement", { status: "CANCELLED" }],
    ["campagne", { status: "CLOSED", status_reason: "ended" }],
  ] as const)("hors ligne, %s : la fiche dit pourquoi le retrait attend", async (kind, over) => {
    await openEditor(kind, over);
    expect(screen.queryByText(OFFLINE)).not.toBeInTheDocument();
    goOffline();
    expect(screen.getByText(OFFLINE)).toBeInTheDocument();
    expect(removeButton()).toBeDisabled();
  });

  it.each(["closed_by_organization", "ended"])("campagne close (%s) : la photo se retire encore", async (status_reason) => {
    const { url, detail } = await openEditor("campagne", { status: "CLOSED", status_reason });
    const patch = patchAnswers(url, detail({ status: "CLOSED", status_reason, image: null }));
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith(url, { image: null }));
    expect(await screen.findByText("Photo retirée.")).toBeInTheDocument();
  });

  it.each([
    ["suspendue", { status: "SUSPENDED", status_reason: "signalement" }],
    ["close par le personnel", { status: "CLOSED", status_reason: "closed_by_staff" }],
  ])("campagne %s : la photo est conservée, l'écran dit pourquoi", async (_name, over) => {
    await openEditor("campagne", over);
    expect(screen.getByRole("img", { name: "Photo actuelle" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retirer la photo" })).not.toBeInTheDocument();
    expect(screen.getByText(/La photo ne peut pas être retirée : l'équipe Connecte\+/)).toBeInTheDocument();
  });

  it("campagne suspendue pendant que l'écran est ouvert : le refus est expliqué et l'écran suit", async () => {
    const { url, detail } = await openEditor("campagne");
    vi.spyOn(apiClient, "patch").mockImplementation((async () => {
      answers[url] = detail({ status: "SUSPENDED", status_reason: "signalement" });
      throw refusal(409, { detail: "Cette campagne ne peut plus être modifiée.", code: "campaign_not_editable" });
    }) as never);
    fireEvent.click(removeButton());
    fireEvent.click(await screen.findByRole("button", { name: "Retirer définitivement" }));
    expect(await screen.findByText(/La photo ne peut pas être retirée : l'équipe Connecte\+/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retirer la photo" })).not.toBeInTheDocument());
    expect(screen.getByRole("img", { name: "Photo actuelle" })).toBeInTheDocument();
  });
});

describe("visuel neutre, jamais d'image cassée", () => {
  const screens: [string, (image: string | null) => ReactNode][] = [
    ["carte d'événement", (image) => <EventCardItem event={eventCard({ image }) as never} />],
    ["carte de campagne", (image) => <CampaignCardItem campaign={campaignCard({ image }) as never} />],
  ];
  it.each(screens)("%s : sans photo, ou fichier disparu", (_name, card) => {
    const { container, rerender } = render(<MemoryRouter>{card(null)}</MemoryRouter>);
    expect(container.querySelector("img")).toBeNull();
    rerender(<MemoryRouter>{card(PHOTO)}</MemoryRouter>);
    fireEvent.error(container.querySelector("img") as HTMLImageElement);
    expect(container.querySelector("img")).toBeNull();
  });

  it.each([
    ["événement", "events/x1/", eventDetail, "/events/x1", "/events/:id", <EventDetailPage />],
    ["campagne", "campaigns/x1/", campaignDetail, "/campaigns/x1", "/campaigns/:id", <CampaignDetailPage />],
  ] as const)("fiche publique (%s) : sans photo, ou fichier disparu", async (_name, url, detail, path, route, element) => {
    answers[url] = detail({ image: null });
    const { unmount } = renderAt(path, route, element);
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("img", { name: detail().title })).not.toBeInTheDocument();
    unmount();
    answers[url] = detail();
    renderAt(path, route, element);
    fireEvent.error(await screen.findByRole("img", { name: detail().title }));
    expect(screen.queryByRole("img", { name: detail().title })).not.toBeInTheDocument();
  });

  it("ancienne adresse en échec : la photo qui la remplace s'affiche", () => {
    const { rerender } = render(<ImageWithFallback src={PHOTO} alt="Photo" />);
    fireEvent.error(screen.getByRole("img", { name: "Photo" }));
    expect(screen.queryByRole("img", { name: "Photo" })).not.toBeInTheDocument();
    rerender(<ImageWithFallback src={NEW_PHOTO} alt="Photo" />);
    expect(screen.getByRole("img", { name: "Photo" })).toHaveAttribute("src", NEW_PHOTO);
  });
});

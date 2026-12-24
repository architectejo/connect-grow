import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast } from "sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { MyLegalStatus } from "@/api/types";
import { legalKeys, useMyLegal } from "@/hooks/use-legal";
import { LegalReacceptance } from "./LegalReacceptance";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const V1 = { cgu: "2026-12-v1", confidentialite: "2026-12-v1" };
const V2 = { cgu: "2027-01-v2", confidentialite: "2027-01-v2" };
const oldAcceptance = [{ document: "cgu" as const, version: "2026-11-v0", accepted_at: "2026-11-01T10:00:00Z" }];
const outdated: MyLegalStatus = { acceptances: oldAcceptance, current: V1, up_to_date: false };
const upToDate: MyLegalStatus = {
  acceptances: [{ document: "cgu", version: "2026-12-v1", accepted_at: "2026-12-24T10:00:00Z" }],
  current: V1,
  up_to_date: true,
};

const httpError = (status: number, data: unknown = {}, headers: Record<string, string> = {}) => ({ isAxiosError: true, response: { status, data, headers } });
const outdatedError = httpError(400, { accepted_terms_version: ["Cette version n'est plus en vigueur."] });

/** Appelant minimal, comme AppShell : le bloc suit l'état en cache et disparaît quand il est à jour. */
function Host() {
  const { data } = useMyLegal();
  return data && !data.up_to_date ? <LegalReacceptance status={data} /> : <p>à jour</p>;
}

function setup(status: MyLegalStatus = outdated) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(legalKeys.mine, status);
  render(
    <QueryClientProvider client={client}>
      <Host />
      <input aria-label="champ de la page" />
    </QueryClientProvider>,
  );
  return client;
}

/** Deux pages successives, chacune avec son bloc (le bloc est remonté à chaque changement de page). */
function setupPages() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(legalKeys.mine, outdated);
  const Pages = () => {
    const [page, setPage] = useState(1);
    return (
      <>
        <Host key={page} />
        <button type="button" onClick={() => setPage(2)}>page suivante</button>
      </>
    );
  };
  render(<QueryClientProvider client={client}><Pages /></QueryClientProvider>);
  return client;
}

/** Réponse commandée par le test. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((ok, ko) => {
    resolve = ok;
    reject = ko;
  });
  return { promise, resolve, reject };
}

const checkbox = () => screen.getByRole("checkbox", { name: /J'accepte les conditions générales d'utilisation et la politique de confidentialité/ });
const button = () => screen.getByRole("button", { name: "Accepter" });
const acceptNow = () => {
  fireEvent.click(checkbox());
  fireEvent.click(button());
};

beforeEach(() => vi.restoreAllMocks());

describe("LegalReacceptance (ECA-04b) : présentation", () => {
  it("textes changés : zone nommée, liens vers les deux documents, aucune fermeture", () => {
    setup();
    expect(screen.getByRole("region", { name: "Nos textes ont changé" })).toBeInTheDocument();
    const terms = screen.getByRole("link", { name: "Conditions générales d'utilisation, version 2026-12-v1 (nouvel onglet)" });
    const privacy = screen.getByRole("link", { name: "Politique de confidentialité, version 2026-12-v1 (nouvel onglet)" });
    // Version affichée, et texte ouvert : exactement ce qui est proposé à l'accord
    expect(terms).toHaveAttribute("href", "/cgu?version=2026-12-v1");
    expect(privacy).toHaveAttribute("href", "/confidentialite?version=2026-12-v1");
    for (const link of [terms, privacy]) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
      expect(link).toHaveClass("min-h-11");
    }
    // Seul bouton : « Accepter » (ni « Fermer » ni « Plus tard »)
    expect(screen.getAllByRole("button")).toEqual([button()]);
    expect(button()).toHaveClass("min-h-11");
  });

  it("compte sans aucune acceptation : texte distinct", () => {
    setup({ acceptances: [], current: V1, up_to_date: false });
    expect(screen.getByRole("region", { name: "Vous n'avez pas encore accepté nos conditions" })).toBeInTheDocument();
    expect(screen.queryByText(/ont changé|nouvelle version/)).not.toBeInTheDocument();
  });

  it("case non précochée ; « Accepter » n'est actif qu'une fois la case cochée", () => {
    const post = vi.spyOn(apiClient, "post");
    setup();
    expect(checkbox()).not.toBeChecked();
    expect(button()).toBeDisabled();
    fireEvent.click(button());
    expect(post).not.toHaveBeenCalled();
    fireEvent.click(checkbox());
    expect(button()).toBeEnabled();
    fireEvent.click(checkbox());
    expect(button()).toBeDisabled();
  });

  it("toute la ligne coche la case (libellé cliquable)", () => {
    setup();
    fireEvent.click(screen.getByText(/J'accepte les conditions/));
    expect(checkbox()).toBeChecked();
  });
});

describe("LegalReacceptance (ECA-04b) : envoi", () => {
  it("succès : versions en vigueur envoyées, cache à jour, bloc retiré, confirmation annoncée", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: upToDate });
    const success = vi.spyOn(toast, "success");
    const client = setup();
    acceptNow();
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    expect(post).toHaveBeenCalledExactlyOnceWith("accounts/me/legal/", { accepted_terms_version: "2026-12-v1", accepted_privacy_version: "2026-12-v1" });
    expect(client.getQueryData(legalKeys.mine)).toEqual(upToDate);
    expect(success).toHaveBeenCalledExactlyOnceWith("Votre accord est enregistré. Merci.");
  });

  it("pas de double envoi pendant l'attente", async () => {
    let resolve!: (value: { data: MyLegalStatus }) => void;
    const post = vi.spyOn(apiClient, "post").mockReturnValue(new Promise((done) => (resolve = done)) as never);
    setup();
    fireEvent.click(checkbox());
    fireEvent.click(button());
    fireEvent.click(button());
    await waitFor(() => expect(button()).toHaveAttribute("aria-disabled", "true"));
    fireEvent.click(button());
    expect(post).toHaveBeenCalledOnce();
    await act(async () => resolve({ data: upToDate }));
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    expect(post).toHaveBeenCalledOnce();
  });

  it("changement de page pendant l'envoi : le nouveau bloc ne renvoie rien", async () => {
    let resolve!: (value: { data: MyLegalStatus }) => void;
    const post = vi.spyOn(apiClient, "post").mockReturnValue(new Promise((done) => (resolve = done)) as never);
    setupPages();
    acceptNow();
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    fireEvent.click(screen.getByRole("button", { name: "page suivante" }));
    acceptNow();
    expect(button()).toHaveAttribute("aria-disabled", "true");
    await act(async () => resolve({ data: upToDate }));
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    expect(post).toHaveBeenCalledOnce();
  });

  it("400 : versions rechargées, message, case décochée, puis nouvelle acceptation avec les nouvelles versions", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(outdatedError);
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...outdated, current: V2 } });
    const success = vi.spyOn(toast, "success");
    setup();
    const focus = vi.spyOn(checkbox(), "focus");
    acceptNow();
    expect(await screen.findByRole("alert")).toHaveTextContent("Ces documents viennent d'être mis à jour.");
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
    expect(get).toHaveBeenCalledExactlyOnceWith("accounts/me/legal/");
    expect(checkbox()).not.toBeChecked();
    expect(checkbox()).toHaveFocus();
    expect(button()).toBeDisabled();
    expect(success).not.toHaveBeenCalled();

    post.mockResolvedValueOnce({ data: { ...upToDate, current: V2 } });
    acceptNow();
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    expect(post).toHaveBeenLastCalledWith("accounts/me/legal/", { accepted_terms_version: "2027-01-v2", accepted_privacy_version: "2027-01-v2" });
  });

  it("429 (quota partagé, jusqu'à une heure) : message sans blocage, case conservée, nouvel essai possible", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(httpError(429, { detail: "Request was throttled." }, { "Retry-After": "3600" }));
    const get = vi.spyOn(apiClient, "get");
    setup();
    acceptNow();
    expect(await screen.findByRole("alert")).toHaveTextContent("Vous pouvez continuer à utiliser Connecte+ et réessayer plus tard.");
    expect(get).not.toHaveBeenCalled();
    expect(checkbox()).toBeChecked();
    await waitFor(() => expect(button()).not.toHaveAttribute("aria-disabled"));
    post.mockResolvedValueOnce({ data: upToDate });
    fireEvent.click(button());
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("erreur réseau : message, aucun succès affiché, nouvel essai possible", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce({ isAxiosError: true, message: "Network Error" });
    const success = vi.spyOn(toast, "success");
    const client = setup();
    acceptNow();
    expect(await screen.findByRole("alert")).toHaveTextContent(/connexion/i);
    expect(success).not.toHaveBeenCalled();
    expect(client.getQueryData(legalKeys.mine)).toEqual(outdated);
    await waitFor(() => expect(button()).not.toHaveAttribute("aria-disabled"));
    post.mockResolvedValueOnce({ data: upToDate });
    fireEvent.click(button());
    expect(await screen.findByText("à jour")).toBeInTheDocument();
  });
});

describe("LegalReacceptance (ECA-04b) : l'accord ne vaut que pour les versions affichées", () => {
  it("versions remplacées pendant que la case est cochée : case décochée, message, rien n'est envoyé sans nouvel accord", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { ...upToDate, current: V2 } });
    const client = setup();
    fireEvent.click(checkbox());
    // Relecture au retour du réseau ou à l'expiration du cache : une autre version est en vigueur
    act(() => void client.setQueryData(legalKeys.mine, { ...outdated, current: V2 }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ces documents viennent d'être mis à jour.");
    expect(checkbox()).not.toBeChecked();
    expect(button()).toBeDisabled();
    fireEvent.click(button());
    expect(post).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: /Conditions générales/ })).toHaveAttribute("href", "/cgu?version=2027-01-v2");

    acceptNow();
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    expect(post).toHaveBeenCalledExactlyOnceWith("accounts/me/legal/", { accepted_terms_version: "2027-01-v2", accepted_privacy_version: "2027-01-v2" });
  });

  it("même état relu sans changement de version : la case reste cochée", async () => {
    const client = setup();
    fireEvent.click(checkbox());
    act(() => void client.setQueryData(legalKeys.mine, { ...outdated, acceptances: [] }));
    expect(await screen.findByRole("region", { name: "Vous n'avez pas encore accepté nos conditions" })).toBeInTheDocument();
    expect(checkbox()).toBeChecked();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("400 reçu après un changement de page : la case cochée entre-temps ne vaut pas pour les nouvelles versions", async () => {
    const answer = deferred<never>();
    const post = vi.spyOn(apiClient, "post").mockReturnValueOnce(answer.promise);
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...outdated, current: V2 } });
    setupPages();
    acceptNow();
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    fireEvent.click(screen.getByRole("button", { name: "page suivante" }));
    fireEvent.click(checkbox());
    await act(async () => answer.reject(outdatedError));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ces documents viennent d'être mis à jour.");
    expect(checkbox()).not.toBeChecked();
    fireEvent.click(button());
    expect(post).toHaveBeenCalledOnce();
  });
});

describe("LegalReacceptance (ECA-04b) : réponses tardives", () => {
  it("réponse arrivée après la connexion d'un autre compte : aucune confirmation, état du second compte intact", async () => {
    const answer = deferred<{ data: MyLegalStatus }>();
    const post = vi.spyOn(apiClient, "post").mockReturnValue(answer.promise as never);
    const success = vi.spyOn(toast, "success");
    const client = setup();
    acceptNow();
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    cleanup();
    client.clear();
    client.setQueryData(legalKeys.mine, { acceptances: [], current: V1, up_to_date: false });
    await act(async () => answer.resolve({ data: upToDate }));
    expect(client.getQueryData(legalKeys.mine)).toEqual({ acceptances: [], current: V1, up_to_date: false });
    expect(success).not.toHaveBeenCalled();
  });

  it("lecture partie avant l'accord et reçue après : le bloc ne réapparaît pas", async () => {
    const answer = deferred<{ data: MyLegalStatus }>();
    const reading = deferred<{ data: MyLegalStatus }>();
    const post = vi.spyOn(apiClient, "post").mockReturnValue(answer.promise as never);
    const get = vi.spyOn(apiClient, "get").mockReturnValue(reading.promise as never);
    const client = setup();
    acceptNow();
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    act(() => void client.refetchQueries({ queryKey: legalKeys.mine }));
    await waitFor(() => expect(get).toHaveBeenCalledOnce());
    await act(async () => answer.resolve({ data: upToDate }));
    expect(await screen.findByText("à jour")).toBeInTheDocument();
    await act(async () => {
      reading.resolve({ data: outdated });
      await new Promise((done) => setTimeout(done, 20));
    });
    expect(client.getQueryData(legalKeys.mine)).toEqual(upToDate);
    expect(screen.getByText("à jour")).toBeInTheDocument();
  });
});

describe("LegalReacceptance (ECA-04b) : focus", () => {
  it("400 alors que l'utilisateur écrit ailleurs : le focus reste dans son champ", async () => {
    const answer = deferred<never>();
    vi.spyOn(apiClient, "post").mockReturnValueOnce(answer.promise);
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...outdated, current: V2 } });
    setup();
    acceptNow();
    const field = screen.getByLabelText("champ de la page");
    field.focus();
    await act(async () => answer.reject(outdatedError));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(field).toHaveFocus();
  });
});

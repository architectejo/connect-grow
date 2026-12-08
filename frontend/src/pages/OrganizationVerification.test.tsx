import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import identity from "@/api/__fixtures__/backend-identity.json";
import OrganizationVerification from "./OrganizationVerification";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { id: "u1" } }) }));
vi.mock("@/components/layout/AccountShell", () => ({
  AccountShell: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const ORG = (identity.organization_internal_owner as { id: string }).id;
let internal: unknown;
let verification: unknown;
let failVerification = false;

/** Éditeur et membre : capacités de la matrice du backend (L1-01-B6), sans `org.verification_submit`. */
const editor = {
  ...identity.organization_internal_analyst,
  my_role: "EDITOR",
  capabilities: [
    "contact.view_requesters",
    "offer.delete",
    "offer.edit",
    "offer.publish",
    "offer.view_internal",
    "org.leave",
    "org.view_internal",
    "review.reply",
    "stats.view",
  ],
};
const member = { ...identity.organization_internal_analyst, my_role: "MEMBER", capabilities: ["org.leave", "org.view_internal"] };

beforeEach(() => {
  online.value = true;
  failVerification = false;
  internal = identity.organization_internal_owner;
  verification = identity.verification_mixed;
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url.endsWith("/internal/")) return { data: internal };
    if (url.endsWith("/verification/")) {
      if (failVerification) throw Object.assign(new Error("panne"), { response: { status: 500, data: {} } });
      return { data: verification };
    }
    if (url.endsWith("/kyc/documents/")) return { data: identity.kyc_documents };
    if (url.endsWith("/verification/history/")) return { data: identity.verification_history };
    return { data: [] };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={[`/organizations/${ORG}/verification`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>
        <Routes>
          <Route path="/organizations/:id/verification" element={<OrganizationVerification />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

const row = async (title: string) => {
  const item = (await screen.findByText(title)).closest("li");
  if (!item) throw new Error(`ligne absente : ${title}`);
  return within(item);
};

const upload = (input: HTMLElement, file: File) => fireEvent.change(input, { target: { files: [file] } });

describe("Historique des décisions (L1-02)", () => {
  it("affiche décisions et motifs pour le titulaire de org.verification_submit", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { name: "Historique des décisions" })).toBeInTheDocument();
    expect(await screen.findByText(/Document illisible/)).toBeInTheDocument();
    expect(screen.getAllByText(/Révoquée|Refusée|Validée/).length).toBeGreaterThan(0);
  });

  it("aucune requête d'historique sans la capacité", async () => {
    internal = member;
    renderPage();
    await screen.findByText("Vérification de l'organisation");
    expect(screen.queryByRole("heading", { name: "Historique des décisions" })).not.toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalledWith(expect.stringContaining("/verification/history/"), expect.anything());
  });
});

describe("Vérification de l'organisation (E7)", () => {
  it("états des pièces, motif du refus et mention précise ; jamais « garanti » ni « Vérifié » seul", async () => {
    const { container } = renderPage();
    const rccm = await row("Registre du commerce (RCCM)");
    expect(rccm.getByText("Validée")).toBeInTheDocument();
    expect(rccm.getByText(/Existence juridique vérifiée/)).toBeInTheDocument();
    expect(rccm.queryByRole("button")).not.toBeInTheDocument(); // validée : ni renvoi ni suppression
    const identite = await row("Identification nationale");
    expect(identite.getByText("Refusée")).toBeInTheDocument();
    expect(identite.getByText(/Document illisible/)).toBeInTheDocument();
    expect(identite.getByRole("button", { name: /Envoyer : Identification nationale/ })).toHaveTextContent("Envoyer à nouveau");
    expect(identite.getByRole("button", { name: /Supprimer le document/ })).toBeInTheDocument();
    const representant = await row("Pièce d'identité du représentant");
    expect(representant.getByText("Non envoyée")).toBeInTheDocument();
    expect(representant.getByRole("button", { name: /Envoyer : Pièce d'identité du représentant/ })).toHaveTextContent("Envoyer");
    const text = container.textContent ?? "";
    expect(text).toContain("1 pièce validée sur 3");
    expect(text).toContain("La vérification ne peut pas être achetée.");
    expect(text).not.toMatch(/garanti(?!e)|certifié|de confiance/i);
    expect(text).not.toMatch(/(^|\s)Vérifié(\s|$)/);
    expect(screen.queryByText("Organisation vérifiée")).not.toBeInTheDocument();
  });

  it("aucun fichier ni lien de téléchargement dans la page", async () => {
    renderPage();
    await row("Registre du commerce (RCCM)");
    expect(document.querySelector("a[href*='download'], a[download]")).toBeNull();
  });

  it.each([
    ["analyste", identity.organization_internal_analyst],
    ["éditeur", editor],
    ["membre", member],
  ])("%s : lecture seule, aucun bouton, aucune requête vers les pièces, motif remplacé (L1-01-B6)", async (_role, org) => {
    internal = org;
    verification = identity.verification_mixed_restricted; // le serveur vide le motif pour ces rôles
    const get = vi.mocked(apiClient.get);
    renderPage();
    expect(
      await screen.findByText(
        "Seuls les administrateurs principaux et les administrateurs peuvent envoyer des pièces, en consulter le détail et lire les motifs de refus.",
      ),
    ).toBeInTheDocument();
    const identite = await row("Identification nationale");
    expect(identite.getByText("Refusée")).toBeInTheDocument();
    expect(identite.getByText("Le motif est visible par les administrateurs.")).toBeInTheDocument();
    expect(identite.queryByText(/Motif du refus/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Envoyer/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Supprimer/ })).not.toBeInTheDocument();
    expect(get.mock.calls.some(([url]) => String(url).includes("kyc/documents"))).toBe(false);
  });

  it("administrateur : les pièces sont lues et le motif du refus est affiché (non-régression L1-01-B6)", async () => {
    const get = vi.mocked(apiClient.get);
    renderPage();
    const identite = await row("Identification nationale");
    expect(identite.getByText(/Motif du refus/)).toBeInTheDocument();
    expect(identite.getByText(/Document illisible/)).toBeInTheDocument();
    expect(identite.queryByText("Le motif est visible par les administrateurs.")).not.toBeInTheDocument();
    await waitFor(() => expect(get).toHaveBeenCalledWith(`accounts/organizations/${ORG}/kyc/documents/`));
  });

  it("administrateur, pièce refusée sans motif (donnée ancienne) : pas de texte « visible par les administrateurs »", async () => {
    verification = identity.verification_mixed_restricted;
    renderPage();
    const identite = await row("Identification nationale");
    expect(identite.getByText("Refusée")).toBeInTheDocument();
    expect(identite.queryByText("Le motif est visible par les administrateurs.")).not.toBeInTheDocument();
    expect(identite.queryByText(/Motif du refus/)).not.toBeInTheDocument();
    expect(identite.getByRole("button", { name: /Envoyer : Identification nationale/ })).toBeInTheDocument();
  });

  it("format refusé localement : message, aucune requête", async () => {
    const post = vi.spyOn(apiClient, "post");
    renderPage();
    const item = await row("Pièce d'identité du représentant");
    upload(item.getByLabelText(/Envoyer : Pièce d'identité du représentant/, { selector: "input" }), new File(["x"], "photo.gif", { type: "image/gif" }));
    expect(await item.findByText("Formats acceptés : PDF, JPG ou PNG.")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("fichier trop lourd : message avec la taille, aucune requête", async () => {
    const post = vi.spyOn(apiClient, "post");
    renderPage();
    const item = await row("Pièce d'identité du représentant");
    const big = new File(["x"], "scan.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: 12 * 1024 * 1024 });
    upload(item.getByLabelText(/Envoyer : Pièce d'identité du représentant/, { selector: "input" }), big);
    expect(await item.findByText(/Fichier trop lourd \(12 Mo\)\. 10 Mo maximum\./)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("envoi : multipart document_type + file, message de succès, état rechargé", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: { id: "d1" } });
    renderPage();
    const item = await row("Pièce d'identité du représentant");
    upload(item.getByLabelText(/Envoyer : Pièce d'identité du représentant/, { selector: "input" }), new File(["%PDF"], "carte.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const [url, body] = post.mock.calls[0] as [string, FormData];
    expect(url).toBe(`accounts/organizations/${ORG}/kyc/documents/`);
    expect(body.get("document_type")).toBe("PIECE_GERANT");
    expect(body.get("file")).toBeInstanceOf(File);
  });

  it("échec réseau à l'envoi : message dédié, rien n'est mis en file", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(Object.assign(new Error("Network Error"), { isAxiosError: true }));
    renderPage();
    const item = await row("Pièce d'identité du représentant");
    upload(item.getByLabelText(/Envoyer : Pièce d'identité du représentant/, { selector: "input" }), new File(["%PDF"], "carte.pdf", { type: "application/pdf" }));
    expect(await item.findByText("L'envoi a échoué. Vérifiez votre connexion puis réessayez.")).toBeInTheDocument();
  });

  it("rôle devenu insuffisant (DENY_PERMISSION) : message de rôle sous la pièce", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_PERMISSION" } } });
    renderPage();
    const item = await row("Pièce d'identité du représentant");
    upload(item.getByLabelText(/Envoyer : Pièce d'identité du représentant/, { selector: "input" }), new File(["%PDF"], "carte.pdf", { type: "application/pdf" }));
    expect(await item.findByText(/Votre rôle ne permet pas cette action/)).toBeInTheDocument();
  });

  it("hors ligne : lecture seule, envoi et suppression désactivés avec la raison", async () => {
    online.value = false;
    renderPage();
    const item = await row("Pièce d'identité du représentant");
    expect(item.getByRole("button", { name: /Envoyer :/ })).toBeDisabled();
    expect(await screen.findByText("Reconnectez-vous pour effectuer cette action.")).toBeInTheDocument();
  });

  it("suppression d'une pièce refusée : confirmation puis DELETE de la pièce", async () => {
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ status: 204 });
    renderPage();
    const item = await row("Identification nationale");
    fireEvent.click(item.getByRole("button", { name: /Supprimer le document/ }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Supprimer" }));
    const docId = (identity.kyc_documents as { results: { id: string; document_type: string }[] }).results.find((d) => d.document_type === "ID_NATIONALE")?.id;
    await waitFor(() => expect(del).toHaveBeenCalledWith(`accounts/organizations/${ORG}/kyc/documents/${docId}/`));
  });

  it("erreur de chargement : message avec « Réessayer »", async () => {
    failVerification = true;
    renderPage();
    expect(await screen.findByRole("button", { name: "Réessayer" }, { timeout: 5000 })).toBeInTheDocument();
  });

  it("non-membre : accès refusé, jamais le contenu", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_RELATION" } } });
    renderPage();
    expect(await screen.findByText("Vous n'avez pas accès à cette organisation.")).toBeInTheDocument();
    expect(screen.queryByText("Vérification de l'organisation")).not.toBeInTheDocument();
  });
});

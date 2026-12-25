import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import OrganizationNameChange from "./OrganizationNameChange";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { id: "u1", phone: "+243810000000" } }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));

globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

const ORG = "11111111-1111-4111-8111-111111111111";
const baseOrg = {
  id: ORG, name: "Atelier X", org_type: "ENTREPRISE", description: "", logo: null, nif: null, city_id: null, commune_id: null, category_ids: [],
  created_at: "2026-11-01T08:00:00Z", my_role: "ADMIN", legal_name: "Atelier X SARL", name_locked: true, name_change: { open_request_id: null },
  capabilities: ["org.view_internal", "org.request_name_change", "org.verification_submit", "org.edit_profile"],
  verification: { required: [], verified_claims: [], summary: { complete: false, label: null } },
  lifecycle: { status: "ACTIVE", since: "2026-11-01T08:00:00Z", closure_effective_at: null, origin: null },
  restrictions: { suspended: false, measures: [] }, restricted_capabilities: [],
};
const request = (patch: Record<string, unknown> = {}) => ({
  id: "22222222-2222-4222-8222-222222222222", status: "DOCUMENTS_REQUIRED", change_type: "LEGAL_NAME_CHANGE", current_display_name: "Atelier X",
  current_legal_name: "Atelier X SARL", proposed_display_name: "", proposed_legal_name: "Atelier Y SARL", reason_code: "legal_rename", note: "",
  documents: [], requested_at: "2026-11-25T10:00:00Z", decided_at: null, decision_reason: null, is_mine: true, ...patch,
});
const denied = (status: number, body: Record<string, unknown>) => ({ response: { status, data: { detail: "x", ...body }, headers: {} } });

let org: Record<string, unknown>;
let requests: unknown[];
let listFails = false;

beforeEach(() => {
  online.value = true;
  org = baseOrg;
  requests = [];
  listFails = false;
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url.endsWith("/internal/")) return { data: org };
    if (url.endsWith("/name-change-requests/")) {
      if (listFails) throw Object.assign(new Error("panne"), { response: { status: 500, data: {} } });
      return { data: { count: requests.length, next: null, previous: null, results: requests } };
    }
    return { data: { max_categories_per_context: 3, name_min_length: 2, name_max_length: 80, description_max_length: 500 } };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={[`/organizations/${ORG}/name-change`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>
        <Routes>
          <Route path="/organizations/:id/name-change" element={<OrganizationNameChange />} />
          <Route path="/organizations/:id/edit" element={<p>Page du profil</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

const fillLegal = async () => {
  fireEvent.click(await screen.findByRole("radio", { name: new RegExp(fr.nameChange.type.LEGAL_NAME_CHANGE) }));
  fireEvent.change(screen.getByLabelText(fr.nameChange.field.legalNew), { target: { value: "Atelier Y SARL" } });
  fireEvent.change(screen.getByLabelText(fr.nameChange.reasonLabel), { target: { value: "legal_rename" } });
  fireEvent.click(screen.getByRole("checkbox", { name: fr.nameChange.confirmLabel }));
  fireEvent.change(screen.getByLabelText(fr.team.passwordLabel), { target: { value: "motdepasse" } });
};

describe("OrganizationNameChange (E26)", () => {
  it("nom non verrouillé : redirection vers le profil", async () => {
    org = { ...baseOrg, name_locked: false };
    renderPage();
    expect(await screen.findByText("Page du profil")).toBeInTheDocument();
  });

  it("sans org.request_name_change : accès refusé, aucune lecture de la liste", async () => {
    org = { ...baseOrg, capabilities: ["org.view_internal"] };
    renderPage();
    expect(await screen.findByText(fr.errors.deny.PERMISSION.org)).toBeInTheDocument();
    expect(vi.mocked(apiClient.get).mock.calls.some(([url]) => String(url).includes("name-change-requests"))).toBe(false);
  });

  it("erreur de lecture : « Réessayer » et aucun formulaire", async () => {
    listFails = true;
    renderPage();
    // Une panne serveur est relancée une fois, après environ 1 s : le délai par défaut (1 s) ne suffit pas.
    expect(await screen.findByRole("button", { name: fr.common.retry }, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("formulaire : aucun type présélectionné, envoi du corps du contrat puis suivi", async () => {
    const post = vi.spyOn(apiClient, "post").mockImplementation((async () => {
      requests = [request()];
      return { data: requests[0] };
    }) as never);
    renderPage();
    await screen.findByText(fr.nameChange.before.noInherit);
    for (const radio of screen.getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(screen.getByText(fr.nameChange.before.redo)).toBeInTheDocument();
    await fillLegal();
    fireEvent.click(screen.getByRole("button", { name: fr.nameChange.submit }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/name-change-requests/`, {
      change_type: "LEGAL_NAME_CHANGE", proposed_display_name: "", proposed_legal_name: "Atelier Y SARL", reason_code: "legal_rename", note: "", confirm: true, password: "motdepasse",
    });
    expect(await screen.findByText(fr.nameChange.statusBody.DOCUMENTS_REQUIRED)).toBeInTheDocument();
    expect(screen.getByText(fr.nameChange.underVerification)).toBeInTheDocument();
    expect(screen.getByText(fr.nameChange.docs.noBadge)).toBeInTheDocument();
  });

  it("correction : champs préremplis ; rien de modifié = message local, aucun envoi", async () => {
    const post = vi.spyOn(apiClient, "post");
    renderPage();
    fireEvent.click(await screen.findByRole("radio", { name: new RegExp(fr.nameChange.type.TYPO_CORRECTION) }));
    expect(screen.getByLabelText(fr.nameChange.field.displayCorrected)).toHaveValue("Atelier X");
    fireEvent.click(screen.getByRole("checkbox", { name: fr.nameChange.confirmLabel }));
    fireEvent.change(screen.getByLabelText(fr.team.passwordLabel), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: fr.nameChange.submit }));
    expect(await screen.findByText(fr.nameChange.err.nothing)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("403 reauthentication_failed : message sur le mot de passe, champ vidé", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(403, { code: "reauthentication_failed" }));
    renderPage();
    await fillLegal();
    fireEvent.click(screen.getByRole("button", { name: fr.nameChange.submit }));
    expect(await screen.findByText(fr.errors.code.reauthentication_failed)).toBeInTheDocument();
    expect((screen.getByLabelText(fr.team.passwordLabel) as HTMLInputElement).value).toBe("");
    expect(screen.getByLabelText(fr.nameChange.field.legalNew)).toHaveValue("Atelier Y SARL");
  });

  it("409 name_change_already_open : relecture et suivi de la demande ouverte", async () => {
    vi.spyOn(apiClient, "post").mockImplementation((async () => {
      requests = [request({ status: "PENDING_REVIEW" })];
      throw denied(409, { code: "name_change_already_open" });
    }) as never);
    renderPage();
    await fillLegal();
    fireEvent.click(screen.getByRole("button", { name: fr.nameChange.submit }));
    expect(await screen.findByText(fr.nameChange.statusBody.PENDING_REVIEW)).toBeInTheDocument();
    expect(screen.getAllByText(fr.nameChange.err.alreadyOpen).length).toBeGreaterThan(0);
  });

  it("409 name_change_not_required : message et lien vers le profil, sans redirection", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(409, { code: "name_change_not_required" }));
    renderPage();
    await fillLegal();
    fireEvent.click(screen.getByRole("button", { name: fr.nameChange.submit }));
    expect(await screen.findByText(fr.nameChange.err.notRequired)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: fr.nameChange.modifyProfile })).toBeInTheDocument();
  });

  it("suivi : annulation après confirmation, focus initial sur « Retour »", async () => {
    requests = [request({ status: "PENDING_REVIEW" })];
    const post = vi.spyOn(apiClient, "post").mockImplementation((async () => {
      requests = [request({ status: "CANCELLED" })];
      return { data: requests[0] };
    }) as never);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: fr.nameChange.cancel.open }));
    const dialog = await screen.findByRole("alertdialog");
    await waitFor(() => expect(within(dialog).getByRole("button", { name: fr.nameChange.cancel.back })).toHaveFocus());
    fireEvent.click(within(dialog).getByRole("button", { name: fr.nameChange.cancel.confirm }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/name-change-requests/22222222-2222-4222-8222-222222222222/cancel/`));
    expect(await screen.findByRole("radio", { name: new RegExp(fr.nameChange.type.TYPO_CORRECTION) })).toBeInTheDocument();
  });

  it("annulation refusée (DENY_PERMISSION) : message dans la fenêtre ; demande d'un autre membre : pas de bouton pour un administrateur", async () => {
    requests = [request({ status: "PENDING_REVIEW" })];
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(403, { code: "DENY_PERMISSION" }));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: fr.nameChange.cancel.open }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: fr.nameChange.cancel.confirm }));
    expect(await screen.findByText(fr.errors.deny.PERMISSION.org)).toBeInTheDocument();
  });

  it("demande d'un autre membre : pas d'annulation pour un administrateur", async () => {
    requests = [request({ status: "PENDING_REVIEW", is_mine: false })];
    renderPage();
    await screen.findByText(fr.nameChange.statusBody.PENDING_REVIEW);
    expect(screen.queryByRole("button", { name: fr.nameChange.cancel.open })).not.toBeInTheDocument();
  });

  it("justificatif : contrôle du format, envoi avec name_change_request_id, hors ligne désactivé", async () => {
    requests = [request()];
    const post = vi.spyOn(apiClient, "post").mockImplementation((async () => {
      requests = [request({ status: "PENDING_REVIEW", documents: [{ id: "d1", document_type: "NAME_CHANGE_PROOF", status: "EN_ATTENTE" }] })];
      return { data: {} };
    }) as never);
    renderPage();
    const input = (await screen.findByLabelText(fr.nameChange.docs.fileLabel)) as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "a.exe", { type: "application/x-msdownload" })] } });
    expect(await screen.findByText(fr.verif.badFormat)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: fr.nameChange.docs.submit })).toBeDisabled();
    fireEvent.change(input, { target: { files: [new File(["x"], "preuve.pdf", { type: "application/pdf" })] } });
    fireEvent.click(await screen.findByRole("button", { name: fr.nameChange.docs.submit }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const form = post.mock.calls[0][1] as FormData;
    expect(post.mock.calls[0][0]).toBe(`accounts/organizations/${ORG}/kyc/documents/`);
    expect(form.get("name_change_request_id")).toBe("22222222-2222-4222-8222-222222222222");
    expect(await screen.findByText(fr.kyc.docs.NAME_CHANGE_PROOF.title, { selector: "span" })).toBeInTheDocument();
  });

  it("hors ligne : envoi désactivé", async () => {
    online.value = false;
    renderPage();
    await screen.findByText(fr.nameChange.before.noInherit);
    expect(screen.getByRole("button", { name: fr.nameChange.submit })).toBeDisabled();
  });

  it("demandes précédentes : repliées, avec le motif de refus", async () => {
    requests = [request({ status: "REJECTED", decision_reason: "documents_insufficient" })];
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: fr.nameChange.previous.replace("{{count}}", "1") }));
    expect(await screen.findByText(fr.nameChange.decision.documents_insufficient)).toBeInTheDocument();
  });
});

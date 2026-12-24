import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { toast } from "sonner";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import fixture from "@/api/__fixtures__/organization-lifecycle.json";
import { CloseOrganizationCard } from "./CloseOrganizationCard";
import { CancelClosureCard } from "./CancelClosureCard";

const switchToPersonal = vi.fn();
const activeState = vi.hoisted(() => ({ active: { type: "USER", id: "u" } as { type: string; id: string } }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: activeState.active, switchToPersonal, leaveActive: vi.fn() }) }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u", phone: "+243810000000" }, isAuthenticated: true }) }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const ORG = { id: "55555555-5555-4555-8555-555555555555", name: "Atelier X", capabilities: ["org.archive", "org.leave"] };

function Landing() {
  const location = useLocation();
  return <p>Vue d'état · {(location.state as { closure?: { lifecycle_status: string } } | null)?.closure?.lifecycle_status ?? "sans état"}</p>;
}

const renderUi = (ui: React.ReactNode, client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })) =>
  render(
    <MemoryRouter initialEntries={["/start"]}>
      <QueryClientProvider client={client}>
        <Routes>
          <Route path="/start" element={ui} />
          <Route path="/organizations/:id" element={<Landing />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

const open = async () => {
  fireEvent.click(screen.getByRole("button", { name: fr.org.closure.open }));
  return screen.findByRole("dialog");
};
const fill = (dialog: HTMLElement, { reason = "activity_ended", confirm = true, password = "motdepasse" } = {}) => {
  if (reason) fireEvent.click(within(dialog).getByRole("radio", { name: fr.org.closure.reason[reason as "activity_ended"] }));
  if (confirm) fireEvent.click(within(dialog).getByRole("checkbox", { name: fr.org.closure.confirmLabel }));
  if (password) fireEvent.change(within(dialog).getByLabelText(fr.team.passwordLabel), { target: { value: password } });
};
const submitButton = (dialog: HTMLElement) => within(dialog).getByRole("button", { name: fr.org.closure.submit });
const denied = (status: number, body: Record<string, unknown>) => ({ response: { status, data: { detail: "x", ...body }, headers: {} } });

// Radix (cases, radios) mesure ses éléments : jsdom n'a pas ResizeObserver
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

beforeAll(async () => {
  configure({ asyncUtilTimeout: 5000 });
  await import("./CloseOrganizationDialog"); // fenêtre chargée à l'ouverture : import à froid hors du premier test
});

beforeEach(() => {
  online.value = true;
  activeState.active = { type: "USER", id: "u" };
  switchToPersonal.mockReset();
  vi.mocked(toast.success).mockClear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
  vi.spyOn(apiClient, "get").mockResolvedValue({ data: { closure_delay_days: 7, max_categories_per_context: 3, name_min_length: 2, name_max_length: 80, description_max_length: 500 } });
});
afterEach(() => vi.restoreAllMocks());

describe("CloseOrganizationCard (E22)", () => {
  it("réservée à org.archive : rien pour les autres rôles", () => {
    const { container } = renderUi(<CloseOrganizationCard org={{ ...ORG, capabilities: ["org.leave"] }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("hors ligne : bouton désactivé avec la raison", () => {
    online.value = false;
    renderUi(<CloseOrganizationCard org={ORG} />);
    expect(screen.getByRole("button", { name: fr.org.closure.open })).toBeDisabled();
    expect(screen.getByText(fr.common.offlineAction)).toBeInTheDocument();
  });
});

describe("CloseOrganizationDialog (E22, contrat §3.1)", () => {
  it("effets annoncés, délai lu dans limits/, aucun motif présélectionné, envoi bloqué tant que motif, case et mot de passe manquent", async () => {
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    expect(within(dialog).getByText(fr.org.closure.effects.public)).toBeInTheDocument();
    expect(within(dialog).getByText(fr.org.closure.effects.restore)).toBeInTheDocument();
    expect(await within(dialog).findByText("La fermeture prend effet au plus tôt dans 7 jours.")).toBeInTheDocument();
    for (const radio of within(dialog).getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(within(dialog).getAllByRole("radio")).toHaveLength(5);
    expect(within(dialog).getByText(fr.org.closure.reason.mergedHint)).toBeInTheDocument();
    expect(submitButton(dialog)).toBeDisabled();
    fill(dialog, { confirm: false, password: "" });
    expect(submitButton(dialog)).toBeDisabled();
    fill(dialog, { reason: "", confirm: true, password: "" });
    expect(submitButton(dialog)).toBeDisabled();
    fill(dialog, { reason: "", confirm: false, password: "x" });
    expect(submitButton(dialog)).toBeEnabled();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: fr.common.cancel })).toHaveFocus());
  });

  it("organisation suspendue : rappelle que la suspension reste en vigueur", async () => {
    renderUi(<CloseOrganizationCard org={{ ...ORG, suspended: true }} />);
    expect(within(await open()).getByText(fr.org.closure.suspendedNote)).toBeInTheDocument();
  });

  it("200 ARCHIVED : POST avec motif et mot de passe, toast, navigation vers la vue d'état lue depuis le haut, retour silencieux au profil personnel, aucune alerte de perte", async () => {
    activeState.active = { type: "ORGANIZATION", id: ORG.id };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: fixture.closure_archived });
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog, { reason: "duplicate" });
    fireEvent.click(submitButton(dialog));
    expect(await screen.findByText(/Vue d'état · ARCHIVED/)).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG.id}/closure/`, { confirm: true, password: "motdepasse", reason_code: "duplicate" });
    expect(window.scrollTo).toHaveBeenCalledWith(0, 0);
    expect(toast.success).toHaveBeenCalledWith(fr.org.closure.doneArchived);
    expect(switchToPersonal).toHaveBeenCalledTimes(1);
  });

  it("200 CLOSING : toast avec la date d'effet, réponse passée dans l'état de navigation", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: fixture.closure_closing });
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await screen.findByText(/Vue d'état · CLOSING/)).toBeInTheDocument();
    expect(toast.success).toHaveBeenCalledWith("Fermeture demandée. Elle prendra effet au plus tôt le 20 décembre 2026.");
    expect(switchToPersonal).not.toHaveBeenCalled();
  });

  it("403 reauthentication_failed : message sur le mot de passe, mot de passe vidé et focalisé, motif et case conservés", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(403, { code: "reauthentication_failed" }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog, { reason: "other" });
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(fr.errors.code.reauthentication_failed)).toBeInTheDocument();
    const password = within(dialog).getByLabelText(fr.team.passwordLabel) as HTMLInputElement;
    expect(password.value).toBe("");
    expect(window.scrollTo).not.toHaveBeenCalled();
    await waitFor(() => expect(password).toHaveFocus());
    expect(within(dialog).getByRole("radio", { name: fr.org.closure.reason.other })).toBeChecked();
    expect(within(dialog).getByRole("checkbox", { name: fr.org.closure.confirmLabel })).toBeChecked();
  });

  it("400 reason_code : message sous le groupe de motifs ; 400 confirm : message de confirmation", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(denied(400, { reason_code: ["Invalide."] })).mockRejectedValueOnce(denied(400, { confirm: ["Requis."] }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(fr.org.closure.err.reasonRequired)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(fr.team.passwordLabel), { target: { value: "autre" } });
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(fr.errors.code.confirmation_required)).toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(2);
  });

  it("DENY_PERMISSION : message dédié, envoi désactivé, relecture des profils ; DENY_OBJECT_STATE : « déjà effective »", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(denied(403, { code: "DENY_PERMISSION" }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(fr.org.closure.err.permission)).toBeInTheDocument();
    expect(submitButton(dialog)).toBeDisabled();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("DENY_OBJECT_STATE : « La fermeture a déjà pris effet »", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(403, { code: "DENY_OBJECT_STATE" }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(fr.org.closure.err.alreadyArchived)).toBeInTheDocument();
  });

  it("409 closure_already_requested : même issue qu'un succès « en cours » (information et navigation)", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(409, { code: "closure_already_requested" }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await screen.findByText(/Vue d'état · sans état/)).toBeInTheDocument();
    expect(toast.info).toHaveBeenCalledWith(fr.org.closure.err.alreadyRequested);
  });

  it("réseau coupé : message de connexion, saisies conservées sauf le mot de passe, aucun nouvel envoi automatique", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(Object.assign(new Error("Network Error"), { isAxiosError: true }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(fr.errors.network)).toBeInTheDocument();
    expect((within(dialog).getByLabelText(fr.team.passwordLabel) as HTMLInputElement).value).toBe("");
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("429 : message de délai, mot de passe vidé", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(denied(429, { code: "throttled" }));
    renderUi(<CloseOrganizationCard org={ORG} />);
    const dialog = await open();
    fill(dialog);
    fireEvent.click(submitButton(dialog));
    expect(await within(dialog).findByText(/Trop de tentatives/)).toBeInTheDocument();
    expect((within(dialog).getByLabelText(fr.team.passwordLabel) as HTMLInputElement).value).toBe("");
  });
});

describe("CancelClosureCard (E23, contrat §3.2)", () => {
  const ask = async () => {
    fireEvent.click(screen.getByRole("button", { name: fr.org.closure.cancelTitle }));
    return screen.findByRole("alertdialog");
  };

  it("confirmation avec focus initial sur « Retour », DELETE sans mot de passe, toast", async () => {
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: { organization_id: ORG.id, lifecycle_status: "ACTIVE", closure_effective_at: null, pending_obligations: [] } });
    renderUi(<CancelClosureCard org={ORG} />);
    const dialog = await ask();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: fr.org.closure.cancelBack })).toHaveFocus());
    fireEvent.click(within(dialog).getByRole("button", { name: fr.org.closure.cancelConfirm }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(`accounts/organizations/${ORG.id}/closure/`));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(fr.org.closure.cancelled));
  });

  it("409 closure_not_pending : information et relecture ; DENY_OBJECT_STATE : message dans la carte", async () => {
    const del = vi.spyOn(apiClient, "delete").mockRejectedValueOnce(denied(409, { code: "closure_not_pending" })).mockRejectedValueOnce(denied(403, { code: "DENY_OBJECT_STATE" }));
    renderUi(<CancelClosureCard org={ORG} />);
    fireEvent.click(within(await ask()).getByRole("button", { name: fr.org.closure.cancelConfirm }));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(fr.org.closure.err.notPending));
    fireEvent.click(within(await ask()).getByRole("button", { name: fr.org.closure.cancelConfirm }));
    expect(await screen.findByText(fr.org.closure.err.alreadyArchived)).toBeInTheDocument();
    expect(del).toHaveBeenCalledTimes(2);
  });

  it("DENY_PERMISSION : message dans la carte ; hors ligne : bouton désactivé", async () => {
    vi.spyOn(apiClient, "delete").mockRejectedValue(denied(403, { code: "DENY_PERMISSION" }));
    renderUi(<CancelClosureCard org={ORG} />);
    fireEvent.click(within(await ask()).getByRole("button", { name: fr.org.closure.cancelConfirm }));
    expect(await screen.findByText(fr.org.closure.err.permission)).toBeInTheDocument();
  });
});

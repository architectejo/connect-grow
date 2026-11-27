import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { organizationKeys } from "@/hooks/use-organizations";
import OrganizationNew from "./OrganizationNew";

const auth = vi.hoisted(() => ({ user: { id: "u1", full_name: "Compte Test", phone_verified: true } as Record<string, unknown>, isAuthenticated: true }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("@/components/layout/AccountShell", () => ({
  AccountShell: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const CITY = "11111111-1111-4111-8111-111111111111";
const COMMUNE = "22222222-2222-4222-8222-222222222222";
const CREATED = { id: "33333333-3333-4333-8333-333333333333", name: "Aide Kin", status: "ACTIVE" };

function Landing() {
  const location = useLocation();
  return <p data-testid="landing">{`${location.pathname}|${JSON.stringify(location.state)}`}</p>;
}

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={["/organizations/new"]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>
        <Routes>
          <Route path="/organizations/new" element={<OrganizationNew />} />
          <Route path="/organizations/:id" element={<Landing />} />
          <Route path="/settings" element={<p>réglages</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

beforeEach(() => {
  auth.user = { id: "u1", full_name: "Compte Test", phone_verified: true };
  online.value = true;
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url.includes("limits")) {
      return { data: { max_categories_per_context: 5, name_min_length: 2, name_max_length: 255, description_max_length: 2000 } };
    }
    if (url.includes("cities")) return { data: [{ id: CITY, name: "Kinshasa", communes: [{ id: COMMUNE, name: "Gombe", city: CITY }] }] };
    if (url.includes("categories")) return { data: [{ id: "44444444-4444-4444-8444-444444444444", name: "Mode", slug: "mode" }] };
    return { data: [] };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const fillAndSubmit = async (name = "Aide Kin") => {
  fireEvent.click(await screen.findByRole("radio", { name: /ONG/ }));
  fireEvent.change(screen.getByLabelText("Nom de l'organisation"), { target: { value: name } });
  fireEvent.click(screen.getByRole("button", { name: "Créer l'organisation" }));
};

describe("OrganizationNew (E3)", () => {
  it("numéro de connexion non vérifié : message bloquant à la place du formulaire", async () => {
    auth.user = { id: "u1", full_name: "Compte Test", phone_verified: false };
    renderPage();
    expect(await screen.findByText("Vérifiez d'abord votre numéro de connexion")).toBeInTheDocument();
    expect(screen.queryByLabelText("Nom de l'organisation")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Vérifier mon numéro" })).toHaveAttribute("href", "/settings?tab=contact");
  });

  it("champ phone_verified inconnu : le formulaire s'affiche (le serveur décidera)", async () => {
    auth.user = { id: "u1", full_name: "Compte Test" };
    renderPage();
    expect(await screen.findByLabelText("Nom de l'organisation")).toBeInTheDocument();
  });

  it("type et nom obligatoires : rien n'est envoyé tant que le formulaire est invalide", async () => {
    const post = vi.spyOn(apiClient, "post");
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Créer l'organisation" }));
    expect(await screen.findByText("Choisissez un type d'organisation.")).toBeInTheDocument();
    expect(screen.getByText(/Saisissez le nom de l'organisation/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("le type se choisit aux flèches (groupe radio à un seul arrêt de tabulation)", async () => {
    renderPage();
    const first = await screen.findByRole("radio", { name: /Entreprise/ });
    expect(first).toHaveAttribute("tabindex", "0");
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(screen.getByRole("radio", { name: /Boutique/ })).toHaveAttribute("aria-checked", "true");
  });

  it("création : corps JSON conforme, sans vendeur ni statut, puis aperçu de l'organisation SANS bascule automatique", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: CREATED });
    renderPage();
    await fillAndSubmit();
    const landing = await screen.findByTestId("landing");
    expect(landing).toHaveTextContent(`/organizations/${CREATED.id}|{"justCreated":true}`);
    expect(post).toHaveBeenCalledTimes(1);
    const [url, body] = post.mock.calls[0] as [string, Record<string, unknown>];
    expect(url).toBe("accounts/organizations/");
    expect(body).toEqual({ name: "Aide Kin", org_type: "ONG", description: "", nif: "", category_ids: [], city_id: null, commune_id: null });
    for (const key of ["seller", "status", "my_role", "id", "created_by"]) expect(body).not.toHaveProperty(key);
  });

  it("409 account_review_required : texte neutre du contrat, sans lien « Mes profils » ni conseil, saisie conservée", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 409, data: { detail: "x", code: "account_review_required" } } });
    renderPage();
    await fillAndSubmit();
    const alert = await screen.findByText("Votre compte doit être examiné par l'équipe Connecte+ avant de créer ou de rejoindre d'autres organisations.");
    expect(alert.textContent).not.toMatch(/\d/);
    expect(screen.queryByRole("link", { name: "Voir mes profils" })).not.toBeInTheDocument();
    expect(document.querySelector('a[href="/profiles"]')).toBeNull();
    expect(document.body.textContent).not.toMatch(/maximal|plafond|quitte[rz]|archivez/i);
    expect(screen.getByLabelText("Nom de l'organisation")).toHaveValue("Aide Kin");
    expect(screen.getByRole("button", { name: "Créer l'organisation" })).toBeEnabled();
  });

  it("429 sans Retry-After : message générique sans chiffre, bouton désactivé", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 429, data: { detail: "Request was throttled." }, headers: {} } });
    renderPage();
    await fillAndSubmit();
    const alert = await screen.findByText("Vous avez créé plusieurs organisations récemment. Réessayez plus tard.");
    expect(alert.textContent).not.toMatch(/\d/);
    expect(screen.queryByText(/throttled/)).not.toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Créer l'organisation" });
    expect(submit).toBeDisabled();
    fireEvent.click(submit);
    expect(post).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Nom de l'organisation")).toHaveValue("Aide Kin");
    // Réactivé dès que la saisie change (pas jusqu'à la sortie de la page)
    fireEvent.change(screen.getByLabelText("Nom de l'organisation"), { target: { value: "Aide Kin 2" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Créer l'organisation" })).toBeEnabled());
  });

  it("429 avec Retry-After : délai en minutes, bouton réactivé à l'échéance (90 s)", async () => {
    // `shouldAdvanceTime` : les attentes de Testing Library et de React Query avancent ; l'échéance est forcée ci-dessous
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 429, data: {}, headers: { "Retry-After": "90" } } });
      renderPage();
      await fillAndSubmit();
      expect(await screen.findByText("Vous avez créé plusieurs organisations récemment. Réessayez dans 2 min.")).toBeInTheDocument();
      const submit = () => screen.getByRole("button", { name: "Créer l'organisation" });
      expect(submit()).toBeDisabled();
      act(() => vi.advanceTimersByTime(80_000));
      expect(submit()).toBeDisabled();
      act(() => vi.advanceTimersByTime(10_000));
      expect(submit()).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("201 en revue de création : même navigation, réponse (avec governance) gardée pour la bannière, aucun texte de seuil", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: { ...CREATED, governance: { primary_admin_state: "OK", under_review: true } } });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
      <MemoryRouter initialEntries={["/organizations/new"]}>
        <QueryClientProvider client={client}>
          <Routes>
            <Route path="/organizations/new" element={<OrganizationNew />} />
            <Route path="/organizations/:id" element={<Landing />} />
          </Routes>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    await fillAndSubmit();
    expect(await screen.findByTestId("landing")).toHaveTextContent(`/organizations/${CREATED.id}|{"justCreated":true}`);
    const cached = client.getQueryData<{ governance?: { under_review: boolean } }>(organizationKeys.internal(CREATED.id));
    expect(cached?.governance?.under_review).toBe(true);
  });

  it("phone_verification_required (403) traité à l'envoi quand le champ est inconnu", async () => {
    auth.user = { id: "u1", full_name: "Compte Test" };
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "phone_verification_required" } } });
    renderPage();
    await fillAndSubmit();
    expect(await screen.findByText("Vérifiez d'abord votre numéro de téléphone de connexion pour créer une organisation.")).toBeInTheDocument();
  });

  it("compte restreint (DENY_SECURITY) : message de limitation", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_SECURITY" } } });
    renderPage();
    await fillAndSubmit();
    expect(await screen.findByText(/temporairement impossible/)).toBeInTheDocument();
  });

  it("erreur de champ du serveur (nom refusé) : affichée sous le champ", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 400, data: { name: ["Ce nom n'est pas valide."] } } });
    renderPage();
    await fillAndSubmit();
    expect(await screen.findByText("Ce nom n'est pas valide.")).toBeInTheDocument();
  });

  it("hors ligne : envoi désactivé, aucune création mise en file, saisie conservée", async () => {
    online.value = false;
    const post = vi.spyOn(apiClient, "post");
    renderPage();
    const submit = await screen.findByRole("button", { name: "Créer l'organisation" });
    expect(submit).toBeDisabled();
    expect(screen.getByText(/Reconnectez-vous pour effectuer cette action/)).toBeInTheDocument();
    fireEvent.click(submit);
    await waitFor(() => expect(post).not.toHaveBeenCalled());
  });

  it("pas de double envoi pendant la création", async () => {
    let resolve: (value: unknown) => void = () => undefined;
    const post = vi.spyOn(apiClient, "post").mockReturnValue(new Promise((r) => (resolve = r)) as never);
    renderPage();
    await fillAndSubmit();
    await waitFor(() => expect(screen.getByRole("button", { name: "Créer l'organisation" })).toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Créer l'organisation" }));
    expect(post).toHaveBeenCalledTimes(1);
    resolve({ status: 201, data: CREATED });
    await screen.findByTestId("landing");
  });
});

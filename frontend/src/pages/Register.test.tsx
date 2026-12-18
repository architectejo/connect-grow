import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Register from "./Register";

const auth = vi.hoisted(() => ({ login: vi.fn() }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: false, login: auth.login }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

beforeAll(() => {
  // Radix (case à cocher, bascules) mesure ses éléments : jsdom n'a pas ResizeObserver
  // input-otp interroge le point sous le curseur : absent de jsdom
  document.elementFromPoint ??= () => null;
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

const VERSIONS = { cgu: "2026-12-v1", confidentialite: "2026-12-v1" };

beforeEach(() => {
  vi.restoreAllMocks();
  // Versions des textes légaux en vigueur (ECA-04)
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url === "accounts/legal/") return { data: VERSIONS };
    throw new Error(`GET inattendu : ${url}`);
  });
});

const Location = () => {
  const { pathname, search } = useLocation();
  return <output data-testid="location">{pathname + search}</output>;
};

const renderAt = (entry: string) =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <QueryClientProvider client={new QueryClient()}>
        <Register />
        <Location />
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe("Register : destination conservée vers la connexion (L1-01-F2)", () => {
  it("?next=/organization-invitation est transmis au lien « Se connecter »", () => {
    renderAt("/register?next=%2Forganization-invitation");
    expect(screen.getByRole("link", { name: "Se connecter" })).toHaveAttribute("href", "/login?next=%2Forganization-invitation");
  });

  it("sans destination : lien simple vers /login", () => {
    renderAt("/register");
    expect(screen.getByRole("link", { name: "Se connecter" })).toHaveAttribute("href", "/login");
  });

  it("une destination externe est refusée (safeNext) : lien simple", () => {
    renderAt("/register?next=%2F%2Fevil.com");
    expect(screen.getByRole("link", { name: "Se connecter" })).toHaveAttribute("href", "/login");
  });
});

describe("Register : retour à la fiche après le code SMS", () => {
  it("revient sur l'événement avec le type et la quantité choisis", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    auth.login.mockResolvedValue({});
    renderAt(`/register?next=${encodeURIComponent("/events/e1?type=t2&qty=3")}`);
    await screen.findByRole("link", { name: "conditions générales d'utilisation" });

    fireEvent.change(screen.getByLabelText("Nom complet"), { target: { value: "Rose Démo" } });
    fireEvent.change(screen.getByLabelText("Numéro de téléphone"), { target: { value: "810000001" } });
    fireEvent.change(screen.getByLabelText("Mot de passe"), { target: { value: "Motdepasse-2026" } });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Recevoir le code par SMS" }));
    await screen.findByRole("button", { name: /Valider|Vérifier|Créer/ });
    fireEvent.change(document.querySelector("input[data-input-otp]") as HTMLInputElement, { target: { value: "123456" } });

    await vi.waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/events/e1?type=t2&qty=3"));
    expect(post).toHaveBeenCalledWith("accounts/register/", expect.objectContaining({ otp_code: "123456" }));
  }, 60_000);
});

/** Remplit le formulaire en mode e-mail (création directe, sans code SMS). */
async function fillEmailForm() {
  fireEvent.change(screen.getByLabelText("Nom complet"), { target: { value: "Rose Démo" } });
  fireEvent.click(screen.getByRole("radio", { name: /E-mail/i }));
  fireEvent.change(await screen.findByLabelText("Adresse e-mail"), { target: { value: "rose@exemple.cd" } });
  fireEvent.change(screen.getByLabelText("Mot de passe"), { target: { value: "Motdepasse-2026" } });
  fireEvent.click(screen.getByRole("checkbox"));
}

describe("Register : acceptation versionnée des CGU et de la confidentialité (ECA-04)", () => {
  it("le libellé contient les deux liens, ouverts dans un nouvel onglet, sans cocher la case", async () => {
    renderAt("/register");
    const terms = await screen.findByRole("link", { name: "conditions générales d'utilisation" });
    const privacy = screen.getByRole("link", { name: "politique de confidentialité" });
    expect(terms).toHaveAttribute("href", "/cgu");
    expect(privacy).toHaveAttribute("href", "/confidentialite");
    for (const link of [terms, privacy]) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
    fireEvent.click(terms);
    expect(screen.getByRole("checkbox")).not.toBeChecked();
  });

  it("envoie les versions acceptées avec l'inscription", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    auth.login.mockResolvedValue({});
    renderAt("/register");
    await fillEmailForm();
    await vi.waitFor(() => expect(screen.getByRole("button", { name: "Créer mon compte" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Créer mon compte" }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        "accounts/register/",
        expect.objectContaining({ email: "rose@exemple.cd", accepted_terms_version: "2026-12-v1", accepted_privacy_version: "2026-12-v1" }),
      ),
    );
  });

  it("affiche sous la case l'erreur du serveur sur la version", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({
      isAxiosError: true,
      response: { status: 400, data: { accepted_terms_version: ["Cette version des CGU n'est plus en vigueur."] } },
    });
    renderAt("/register");
    await fillEmailForm();
    fireEvent.click(screen.getByRole("button", { name: "Créer mon compte" }));
    const error = await screen.findByText("Cette version des CGU n'est plus en vigueur.");
    expect(error).toHaveAttribute("id", "acceptTerms-error");
  });

  it("versions indisponibles : envoi bloqué, message clair et réessai", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValue(new Error("hors ligne"));
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    render(
      <MemoryRouter initialEntries={["/register"]}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <Register />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    await fillEmailForm();
    fireEvent.click(screen.getByRole("button", { name: "Créer mon compte" }));
    expect(await screen.findByText(/conditions d'utilisation n'ont pas pu être chargées/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();

    get.mockResolvedValue({ data: VERSIONS });
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await vi.waitFor(() => expect(screen.queryByText(/n'ont pas pu être chargées/)).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Créer mon compte" }));
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith("accounts/register/", expect.objectContaining({ accepted_terms_version: "2026-12-v1" })));
  });
});

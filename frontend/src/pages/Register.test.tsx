import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeAll, describe, expect, it, vi } from "vitest";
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

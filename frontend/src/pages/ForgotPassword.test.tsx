import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { AuthProvider, useAuth } from "@/contexts/AuthContext";
import { tokenAccount, tokenStorage } from "@/lib/tokens";
import { jwt } from "@/test/jwt";
import ForgotPassword from "./ForgotPassword";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

beforeAll(() => {
  // input-otp mesure ses éléments et interroge le point sous le curseur : absents de jsdom
  document.elementFromPoint ??= () => null;
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

// Machine chargée : les attentes ne doivent pas échouer avant le délai du test
configure({ asyncUtilTimeout: 10_000 });

const me = () => tokenAccount(tokenStorage.getAccess()) ?? "visiteur";

/** Élément commun à toutes les pages, comme la barre du bas : identité et données privées affichées. */
function Shell() {
  const { user } = useAuth();
  const { data } = useQuery({ queryKey: ["account", "favorites"], queryFn: async () => `favoris de ${me()}`, staleTime: Infinity });
  return <output data-testid="ecran">{`${user?.full_name ?? "…"} | ${data ?? "…"}`}</output>;
}

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(apiClient, "get").mockImplementation(async () => ({ data: { id: me(), full_name: me() } }));
  vi.spyOn(apiClient, "post").mockImplementation(async (url: string) => ({
    data: url === "accounts/login/" ? { access: jwt("compte-B"), refresh: "refresh-B" } : {},
  }));
});
afterEach(() => vi.restoreAllMocks());

describe("ForgotPassword sur un appareil partagé (SEC-SESSION)", () => {
  it("B réinitialise son mot de passe alors que A est connecté : plus rien de A à l'écran", async () => {
    tokenStorage.set(jwt("compte-A"), "refresh-A");
    render(
      <MemoryRouter initialEntries={["/forgot-password"]}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <AuthProvider>
            <Routes>
              <Route path="/forgot-password" element={<ForgotPassword />} />
              <Route path="/dashboard" element={<h1>tableau de bord</h1>} />
            </Routes>
            <Shell />
          </AuthProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByTestId("ecran")).toHaveTextContent("compte-A | favoris de compte-A"));

    // Sélecteurs directs : les recherches par rôle sont lentes sur ce parcours (même délai propre que Register.test.tsx)
    const field = (selector: string) => document.querySelector(selector) as HTMLInputElement;
    const type = (selector: string, value: string) => fireEvent.change(field(selector), { target: { value } });
    type("#phone", "810000002");
    fireEvent.submit(field("#phone").form!);
    await screen.findByText("Changer mon mot de passe");
    type("input[data-input-otp]", "123456");
    type("#password", "Motdepasse-2026");
    type("#confirm", "Motdepasse-2026");
    fireEvent.submit(field("#password").form!);

    expect(await screen.findByText("tableau de bord")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("ecran")).toHaveTextContent("compte-B | favoris de compte-B"));
    expect(tokenStorage.getRefresh()).toBe("refresh-B");
  }, 60_000);
});

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import SupportContact from "./SupportContact";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: false }) }));

const config = {
  ticket_categories: [{ code: "OTHER", label: "Autre" }],
  safety_notice: "Ne partagez jamais votre mot de passe.",
  message_max_length: 2000,
};

const renderPage = () =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SupportContact />
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe("SupportContact", () => {
  afterEach(() => vi.restoreAllMocks());

  it("affiche l'avertissement, envoie la demande et montre le jeton du visiteur", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: config });
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: { id: "t1", reference: "SUP-ABCD1234", access_token: "jeton-secret", messages: [] },
    });
    renderPage();
    expect(await screen.findByText("Ne partagez jamais votre mot de passe.")).toBeInTheDocument();
    await screen.findByRole("option", { name: "Autre" });

    fireEvent.click(screen.getByRole("button", { name: "Envoyer ma demande" }));
    expect(await screen.findByText("Saisissez une adresse e-mail valide.")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Votre adresse e-mail"), { target: { value: "a@b.cd" } });
    fireEvent.change(screen.getByLabelText("Sujet"), { target: { value: "OTHER" } });
    fireEvent.change(screen.getByLabelText("Objet"), { target: { value: "Bonjour" } });
    fireEvent.change(screen.getByLabelText("Votre message"), { target: { value: "Aidez-moi" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer ma demande" }));

    await waitFor(() => expect(screen.getByDisplayValue("jeton-secret")).toBeInTheDocument());
    expect(post).toHaveBeenCalledWith("support/tickets/", expect.objectContaining({ email: "a@b.cd", category: "OTHER" }));
  });

  it("affiche le message du plafond de demandes ouvertes", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: config });
    vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, response: { status: 429, data: { code: "support_too_many_open" }, headers: {} } });
    renderPage();
    await screen.findByRole("option", { name: "Autre" });
    fireEvent.change(screen.getByLabelText("Votre adresse e-mail"), { target: { value: "a@b.cd" } });
    fireEvent.change(screen.getByLabelText("Sujet"), { target: { value: "OTHER" } });
    fireEvent.change(screen.getByLabelText("Objet"), { target: { value: "Bonjour" } });
    fireEvent.change(screen.getByLabelText("Votre message"), { target: { value: "Aidez-moi" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer ma demande" }));
    expect(await screen.findByText(/plusieurs demandes ouvertes/)).toBeInTheDocument();
  });
});

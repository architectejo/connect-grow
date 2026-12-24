import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { LegalAcceptancesSection } from "./LegalAcceptancesSection";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const renderSection = () =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <LegalAcceptancesSection />
        <input aria-label="champ de la page" />
      </QueryClientProvider>
    </MemoryRouter>,
  );

const current = { cgu: "2026-12-v1", confidentialite: "2026-12-v1" };

beforeEach(() => vi.restoreAllMocks());

describe("LegalAcceptancesSection (ECA-04)", () => {
  it("liste les documents acceptés avec version, date en français et lien", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        acceptances: [
          { document: "cgu", version: "2026-12-v1", accepted_at: "2026-12-16T10:00:00Z" },
          { document: "confidentialite", version: "2026-12-v1", accepted_at: "2026-12-16T10:00:00Z" },
        ],
        current,
        up_to_date: true,
      },
    });
    renderSection();
    expect(await screen.findByText("Conditions générales d'utilisation")).toBeInTheDocument();
    expect(screen.getAllByText("Version 2026-12-v1, acceptée le 16 décembre 2026")).toHaveLength(2);
    // « Lire » ouvre la version réellement acceptée, pas celle en vigueur au moment du clic (ECA-04b)
    expect(screen.getByRole("link", { name: "Lire : Politique de confidentialité, version 2026-12-v1" })).toHaveAttribute(
      "href",
      "/confidentialite?version=2026-12-v1",
    );
    expect(screen.queryByText(/nouvelle version/)).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("up_to_date = false avec acceptations : ancienne version lisible, message et demande d'accord", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { acceptances: [{ document: "cgu", version: "2026-11-v0", accepted_at: "2026-11-01T10:00:00Z" }], current, up_to_date: false },
    });
    renderSection();
    expect(await screen.findByText(/Une nouvelle version de ces documents est en vigueur/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /version 2026-11-v0/ })).toHaveAttribute("href", "/cgu?version=2026-11-v0");
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Accepter" })).toBeDisabled();
  });

  it("compte à jour avec une version acceptée différente de celle en vigueur : aucune demande d'accord", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { acceptances: [{ document: "cgu", version: "2027-01-v2", accepted_at: "2027-01-05T10:00:00Z" }], current, up_to_date: true },
    });
    renderSection();
    expect(await screen.findByRole("link", { name: /version 2027-01-v2/ })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("accepter depuis la section : la liste montre la nouvelle acceptation, la demande disparaît, focus sur le titre", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { acceptances: [{ document: "cgu", version: "2026-11-v0", accepted_at: "2026-11-01T10:00:00Z" }], current, up_to_date: false },
    });
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({
      data: { acceptances: [{ document: "cgu", version: "2026-12-v1", accepted_at: "2026-12-24T10:00:00Z" }], current, up_to_date: true },
    });
    renderSection();
    fireEvent.click(await screen.findByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Accepter" }));
    expect(await screen.findByText("Version 2026-12-v1, acceptée le 24 décembre 2026")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("checkbox")).not.toBeInTheDocument());
    expect(post).toHaveBeenCalledExactlyOnceWith("accounts/me/legal/", { accepted_terms_version: "2026-12-v1", accepted_privacy_version: "2026-12-v1" });
    expect(screen.getByRole("heading", { name: "Documents acceptés" })).toHaveFocus();
  });

  it("accord enregistré pendant une saisie ailleurs : le focus n'est pas repris", async () => {
    let resolve!: (value: unknown) => void;
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { acceptances: [], current, up_to_date: false } });
    const post = vi.spyOn(apiClient, "post").mockReturnValue(new Promise((done) => (resolve = done)) as never);
    renderSection();
    fireEvent.click(await screen.findByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Accepter" }));
    const field = screen.getByLabelText("champ de la page");
    field.focus();
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    await act(async () => resolve({ data: { acceptances: [], current, up_to_date: true } }));
    await waitFor(() => expect(screen.queryByRole("checkbox")).not.toBeInTheDocument());
    expect(field).toHaveFocus();
  });

  it("aucune acceptation (compte antérieur) : message neutre et demande d'accord, pas d'annonce de nouvelle version", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { acceptances: [], current, up_to_date: false } });
    renderSection();
    expect(
      await screen.findByText("Aucune acceptation enregistrée pour ce compte, créé avant la publication de ces documents."),
    ).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Vous n'avez pas encore accepté nos conditions" })).toBeInTheDocument();
    expect(screen.queryByText(/nouvelle version/)).not.toBeInTheDocument();
  });
});

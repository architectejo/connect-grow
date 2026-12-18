import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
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
    expect(screen.getByRole("link", { name: "Lire : Politique de confidentialité" })).toHaveAttribute("href", "/confidentialite");
    expect(screen.queryByText(/nouvelle version/)).not.toBeInTheDocument();
  });

  it("up_to_date = false avec acceptations : message de nouvelle version", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({
      data: { acceptances: [{ document: "cgu", version: "2026-11-v0", accepted_at: "2026-11-01T10:00:00Z" }], current, up_to_date: false },
    });
    renderSection();
    expect(await screen.findByText(/Une nouvelle version de ces documents est en vigueur/)).toBeInTheDocument();
  });

  it("aucune acceptation (compte antérieur) : message neutre, pas d'alerte de nouvelle version", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { acceptances: [], current, up_to_date: false } });
    renderSection();
    expect(
      await screen.findByText("Aucune acceptation enregistrée pour ce compte, créé avant la publication de ces documents."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/nouvelle version/)).not.toBeInTheDocument();
  });
});

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { splitLegalTitle } from "@/hooks/use-legal";
import LegalPage from "./LegalPage";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const BODY = "# Conditions générales d'utilisation de Connecte+\n\nVersion 2026-12-v1 — projet soumis à validation juridique.\n\n## 1. Qui sommes-nous\n\n> À valider par un juriste : mentions légales.";

const renderPage = (kind: "cgu" | "confidentialite" = "cgu") =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <LegalPage kind={kind} />
      </QueryClientProvider>
    </MemoryRouter>,
  );

beforeEach(() => vi.restoreAllMocks());

describe("LegalPage (ECA-04)", () => {
  it("affiche le titre du document et le corps (version dans le corps, sans doublon)", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { kind: "cgu", version: "2026-12-v1", body: BODY } });
    renderPage();
    expect(await screen.findByRole("heading", { level: 1, name: "Conditions générales d'utilisation de Connecte+" })).toBeInTheDocument();
    // La version est rendue une seule fois, depuis le corps du document
    expect(screen.getAllByText(/Version 2026-12-v1/)).toHaveLength(1);
    expect(screen.getByText("Version 2026-12-v1 — projet soumis à validation juridique.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "1. Qui sommes-nous" })).toBeInTheDocument();
    expect(screen.getByText(/À valider par un juriste/)).toBeInTheDocument();
    // Le titre n'est pas répété dans le corps
    expect(screen.getAllByText("Conditions générales d'utilisation de Connecte+")).toHaveLength(1);
    expect(get).toHaveBeenCalledWith("accounts/legal/cgu/");
  });

  it("erreur : message et réessai", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValueOnce(new Error("hors ligne"));
    renderPage("confidentialite");
    const retry = await screen.findByRole("button", { name: "Réessayer" });
    get.mockResolvedValue({ data: { kind: "confidentialite", version: "2026-12-v2", body: "Texte." } });
    fireEvent.click(retry);
    // Sans titre `#` dans le corps : titre de repli traduit
    expect(await screen.findByRole("heading", { level: 1, name: "Politique de confidentialité" })).toBeInTheDocument();
    expect(screen.queryByText(/Version 2026-12-v2/)).not.toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("accounts/legal/confidentialite/");
  });
});

describe("splitLegalTitle", () => {
  it("sépare le titre `#` en tête du reste", () => {
    expect(splitLegalTitle("# Titre\n\nCorps")).toEqual({ title: "Titre", rest: "\nCorps" });
    expect(splitLegalTitle("## Pas un titre de page\n\nCorps")).toEqual({ title: null, rest: "## Pas un titre de page\n\nCorps" });
  });
});

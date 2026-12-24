import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { LegalKind } from "@/api/types";
import { splitLegalTitle } from "@/hooks/use-legal";
import LegalPage from "./LegalPage";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: false }) }));

const CURRENT = "2026-12-v1";
const OLD = "2026-11-v0";
const BODY = "# Conditions générales d'utilisation de Connecte+\n\nVersion 2026-12-v1 — projet soumis à validation juridique.\n\n## 1. Qui sommes-nous\n\n> À valider par un juriste : mentions légales.";
const OLD_BODY = "# Conditions générales d'utilisation de Connecte+\n\nTexte de l'ancienne version.";

/** API simulée : textes par version (404 si inconnue) et liste des versions publiées. */
function mockApi(versions: string[] = [CURRENT]) {
  return vi.spyOn(apiClient, "get").mockImplementation(async (url: string, config?: { params?: { version?: string } }) => {
    const kind = url.includes("confidentialite") ? "confidentialite" : "cgu";
    if (url.endsWith("/versions/")) return { data: { kind, current: CURRENT, versions } };
    const version = config?.params?.version ?? CURRENT;
    if (!versions.includes(version)) throw { isAxiosError: true, response: { status: 404, data: { detail: "Introuvable." } } };
    return { data: { kind, version, body: version === CURRENT ? BODY : OLD_BODY, is_current: version === CURRENT } };
  });
}

const renderPage = (kind: LegalKind = "cgu", search = "") =>
  render(
    <MemoryRouter initialEntries={[`/${kind}${search}`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <LegalPage kind={kind} />
      </QueryClientProvider>
    </MemoryRouter>,
  );

const versionList = () => screen.queryByRole("navigation", { name: "Versions de ce document" });

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});

describe("LegalPage (ECA-04)", () => {
  it("affiche le titre du document et le corps (version dans le corps, sans doublon)", async () => {
    const get = mockApi();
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
    const get = vi.spyOn(apiClient, "get").mockRejectedValue(new Error("hors ligne"));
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

describe("LegalPage : anciennes versions (ECA-04b)", () => {
  it("?version= : texte archivé, avertissement et lien vers la version en vigueur", async () => {
    const get = mockApi([CURRENT, OLD]);
    renderPage("cgu", `?version=${OLD}`);
    expect(await screen.findByText("Texte de l'ancienne version.")).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("accounts/legal/cgu/", { params: { version: OLD } });
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("Version archivée");
    expect(note).toHaveTextContent("Vous lisez la version 2026-11-v0, qui n'est plus en vigueur.");
    expect(within(note).getByRole("link", { name: "Lire la version en vigueur" })).toHaveAttribute("href", "/cgu");
  });

  it("?version= de la version en vigueur : aucun avertissement", async () => {
    mockApi([CURRENT, OLD]);
    renderPage("cgu", `?version=${CURRENT}`);
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
  });

  it.each(["?version=", "?version=%20"])("paramètre vide (%s) : version en vigueur, sans envoyer de version vide", async (search) => {
    const get = mockApi([CURRENT, OLD]);
    renderPage("cgu", search);
    expect(await screen.findByRole("heading", { level: 2, name: "1. Qui sommes-nous" })).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("accounts/legal/cgu/");
    expect(get.mock.calls.every(([, config]) => config === undefined)).toBe(true);
  });

  it("une seule version publiée : pas de liste", async () => {
    const get = mockApi([CURRENT]);
    renderPage();
    await screen.findByRole("heading", { level: 1 });
    await waitFor(() => expect(get).toHaveBeenCalledWith("accounts/legal/cgu/versions/"));
    expect(versionList()).not.toBeInTheDocument();
  });

  it("plusieurs versions : liste, version en vigueur signalée, version affichée marquée", async () => {
    mockApi([CURRENT, OLD]);
    renderPage();
    await waitFor(() => expect(versionList()).toBeInTheDocument());
    const links = within(versionList()!).getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href"), link.getAttribute("aria-current")])).toEqual([
      ["Version 2026-12-v1 (en vigueur)", "/cgu", "page"],
      ["Version 2026-11-v0", "/cgu?version=2026-11-v0", null],
    ]);
    for (const link of links) expect(link).toHaveClass("min-h-11");
  });

  it("choisir une version : nouveau texte, retour en haut et focus sur le titre", async () => {
    mockApi([CURRENT, OLD]);
    renderPage();
    fireEvent.click(await screen.findByRole("link", { name: "Version 2026-11-v0" }));
    expect(await screen.findByText("Texte de l'ancienne version.")).toBeInTheDocument();
    expect(window.scrollTo).toHaveBeenCalledWith(0, 0);
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
    expect(screen.getByRole("link", { name: "Version 2026-11-v0" })).toHaveAttribute("aria-current", "page");
  });

  it("version inconnue (404) : message et lien vers la version en vigueur, sans « Réessayer »", async () => {
    mockApi([CURRENT, OLD]);
    renderPage("confidentialite", "?version=1999-v9");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Version introuvable");
    expect(within(alert).getByRole("link", { name: "Lire la version en vigueur" })).toHaveAttribute("href", "/confidentialite");
    expect(screen.queryByRole("button", { name: "Réessayer" })).not.toBeInTheDocument();
    // La valeur de l'URL n'est jamais recopiée à l'écran
    expect(screen.queryByText(/1999-v9/)).not.toBeInTheDocument();
  });

  it("liste des versions indisponible : le texte reste lisible, sans erreur affichée", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.endsWith("/versions/")) throw new Error("indisponible");
      return { data: { kind: "cgu", version: CURRENT, body: BODY } };
    });
    renderPage();
    expect(await screen.findByRole("heading", { level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
    expect(versionList()).not.toBeInTheDocument();
  });
});

describe("splitLegalTitle", () => {
  it("sépare le titre `#` en tête du reste", () => {
    expect(splitLegalTitle("# Titre\n\nCorps")).toEqual({ title: "Titre", rest: "\nCorps" });
    expect(splitLegalTitle("## Pas un titre de page\n\nCorps")).toEqual({ title: null, rest: "## Pas un titre de page\n\nCorps" });
  });
});

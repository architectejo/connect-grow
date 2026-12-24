import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { MyLegalStatus } from "@/api/types";
import { LegalAcceptancesSection } from "@/components/settings/LegalAcceptancesSection";
import { AppShell } from "./AppShell";

const session = vi.hoisted(() => ({ isAuthenticated: true }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => session }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: { type: "USER" }, lost: null }) }));
vi.mock("./Navbar", () => ({ default: () => <header>barre</header> }));
vi.mock("@/components/landing/FooterSection", () => ({ default: () => <footer>pied</footer> }));

const current = { cgu: "2026-12-v1", confidentialite: "2026-12-v1" };
const outdated: MyLegalStatus = {
  acceptances: [{ document: "cgu", version: "2026-11-v0", accepted_at: "2026-11-01T10:00:00Z" }],
  current,
  up_to_date: false,
};
const upToDate: MyLegalStatus = { acceptances: [{ document: "cgu", version: "2026-12-v1", accepted_at: "2026-12-24T10:00:00Z" }], current, up_to_date: true };

const Page = ({ name, bare }: { name: string; bare?: boolean }) => (
  <AppShell bare={bare}>
    <h1>{name}</h1>
    <Link to="/">vers accueil</Link>
    <Link to="/marketplace">vers marketplace</Link>
  </AppShell>
);

const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/" element={<Page name="accueil" bare />} />
          <Route path="/marketplace" element={<Page name="marketplace" />} />
          <Route path="/cgu" element={<Page name="cgu" />} />
          <Route path="/confidentialite" element={<Page name="confidentialite" />} />
          <Route path="/settings" element={<AppShell><LegalAcceptancesSection /></AppShell>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

const banner = () => screen.queryByRole("region", { name: "Nos textes ont changé" });
/** Laisse aboutir la lecture simulée avant d'affirmer qu'aucun bandeau n'est apparu. */
const settle = () => act(async () => void (await new Promise((done) => setTimeout(done, 20))));

beforeEach(() => {
  vi.restoreAllMocks();
  session.isAuthenticated = true;
});

describe("AppShell : bandeau de réacceptation (ECA-04b)", () => {
  it("connecté dont l'acceptation n'est pas à jour : bandeau dans le contenu, la page reste utilisable", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    renderAt("/marketplace");
    expect(await screen.findByRole("region", { name: "Nos textes ont changé" })).toBeInTheDocument();
    expect(screen.getByRole("main")).toContainElement(banner());
    expect(screen.getByRole("heading", { name: "marketplace" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("page pleine largeur (accueil) : bandeau dans un conteneur, sous la barre fixe", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    renderAt("/");
    const region = await screen.findByRole("region", { name: "Nos textes ont changé" });
    expect(region.parentElement).toHaveClass("container");
  });

  it("acceptation à jour : rien", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: upToDate });
    renderAt("/marketplace");
    await waitFor(() => expect(get).toHaveBeenCalledOnce());
    await settle();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("visiteur : aucune lecture, aucun bandeau", async () => {
    session.isAuthenticated = false;
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    renderAt("/marketplace");
    await settle();
    expect(get).not.toHaveBeenCalled();
    expect(banner()).not.toBeInTheDocument();
  });

  it("pendant le chargement : rien, ni squelette ni emplacement vide", () => {
    vi.spyOn(apiClient, "get").mockReturnValue(new Promise(() => {}) as never);
    renderAt("/marketplace");
    expect(screen.getByRole("main").firstElementChild).toBe(screen.getByRole("heading", { name: "marketplace" }));
  });

  it("lecture en échec : rien, et pas de nouvel appel à chaque page", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValue(new Error("hors ligne"));
    renderAt("/marketplace");
    await waitFor(() => expect(get).toHaveBeenCalledOnce());
    await settle();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "vers accueil" }));
    await settle();
    expect(screen.getByRole("heading", { name: "accueil" })).toBeInTheDocument();
    expect(get).toHaveBeenCalledOnce();
  });

  it("changement de page : bandeau immédiat, sans nouvelle lecture", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    renderAt("/marketplace");
    await screen.findByRole("region", { name: "Nos textes ont changé" });
    fireEvent.click(screen.getByRole("link", { name: "vers accueil" }));
    expect(await screen.findByRole("heading", { name: "accueil" })).toBeInTheDocument();
    expect(banner()).toBeInTheDocument();
    await settle();
    expect(get).toHaveBeenCalledOnce();
  });

  it.each(["/cgu", "/confidentialite", "/cgu?version=2026-11-v0"])("%s : pas de bandeau au-dessus du texte à lire", async (path) => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    renderAt(path);
    await waitFor(() => expect(get).toHaveBeenCalled());
    await settle();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("paramètres, onglet Sécurité : une seule demande, celle de la section", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    renderAt("/settings?tab=security");
    const region = await screen.findByRole("region", { name: "Nos textes ont changé" });
    await settle();
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    expect(screen.getByRole("region", { name: "Documents acceptés" })).toContainElement(region);
  });

  it("accord enregistré : bandeau retiré, focus replacé sur le contenu", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: outdated });
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: upToDate });
    renderAt("/marketplace");
    fireEvent.click(await screen.findByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Accepter" }));
    await waitFor(() => expect(banner()).not.toBeInTheDocument());
    expect(screen.getByRole("main")).toHaveFocus();
  });
});

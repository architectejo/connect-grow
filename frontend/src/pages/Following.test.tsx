import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Following from "./Following";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const auth = vi.hoisted(() => ({ user: { id: "u1" } as { id: string } | null }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: auth.user, isAuthenticated: !!auth.user }) }));

const row = (over: Record<string, unknown> = {}) => ({
  context_type: "ORGANIZATION",
  context_id: "o1",
  display_name: "Atelier Tech Kinshasa",
  photo: null,
  org_type: "ENTREPRISE",
  notify_posts: true,
  followed_at: "2026-12-01T10:00:00Z",
  is_available: true,
  ...over,
});
let results: unknown[] = [];
let failing = false;

beforeEach(() => {
  auth.user = { id: "u1" };
  results = [];
  failing = false;
  vi.spyOn(apiClient, "get").mockImplementation((async () => {
    if (failing) throw new Error("réseau");
    return { data: { count: results.length, next: null, previous: null, results } };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const renderPage = () =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Following />
      </QueryClientProvider>
    </MemoryRouter>,
  );

vi.setConfig({ testTimeout: 20_000 });
beforeAll(() => {
  configure({ asyncUtilTimeout: 5000 });
});

describe("Mes abonnements", () => {
  it("liste vide", async () => {
    renderPage();
    expect(await screen.findByText("Vous ne suivez encore aucune page.")).toBeInTheDocument();
  });

  it("une page suivie : lien, notification réglable, désabonnement nommé", async () => {
    results = [row()];
    renderPage();
    expect(await screen.findByRole("link", { name: "Atelier Tech Kinshasa" })).toHaveAttribute("href", "/organizations/o1/page");
    expect(screen.getByRole("switch", { name: /Notifications de nouvelles publications de Atelier Tech Kinshasa/ })).toBeChecked();
    expect(screen.getByRole("button", { name: "Ne plus suivre Atelier Tech Kinshasa" })).toBeInTheDocument();
  });

  it("cible indisponible : la ligne reste, sans nom, et permet de se désabonner", async () => {
    results = [row({ display_name: null, org_type: null, is_available: false })];
    renderPage();
    expect(await screen.findByText("Page indisponible", { selector: "p" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ne plus suivre Page indisponible" })).toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });

  it("erreur : Réessayer", async () => {
    failing = true;
    renderPage();
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
  });

  it("sans compte : invitation à se connecter", async () => {
    auth.user = null;
    renderPage();
    expect(await screen.findByRole("link", { name: "Se connecter" })).toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalled();
  });
});

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import identity from "@/api/__fixtures__/backend-identity.json";
import PostDetail from "./PostDetail";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u1" }, isAuthenticated: true }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: { type: "USER", id: "u1", name: "Marie", capabilities: [], confirmed: true }, contexts: [], isLoading: false }),
}));
vi.mock("@/hooks/use-features", () => ({ useFeatures: () => ({ exchangeEnabled: false }) }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });
// jsdom n'a pas les observateurs utilisés par le carrousel de photos
beforeEach(() => {
  const Observer = class { observe() {} unobserve() {} disconnect() {} };
  vi.stubGlobal("IntersectionObserver", Observer);
  vi.stubGlobal("ResizeObserver", Observer);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const DIALOG = "Publier aussi sur mes réseaux";

async function openPost(overrides: Record<string, unknown>) {
  const post = { ...identity.post_detail_organization, id: "p1", is_owner: true, status: "ACTIVE", ...overrides };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url === "marketplace/posts/p1/") return { data: post };
    throw new Error("hors sujet");
  }) as never);
  render(
    <MemoryRouter initialEntries={[{ pathname: "/post/p1", state: { justPublished: true } }]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/post/:id" element={<PostDetail />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  await screen.findAllByText(post.title);
}

describe("fiche d'offre : proposition de partage après publication", () => {
  it("propose au propriétaire d'une offre active, puis se ferme pour de bon", async () => {
    await openPost({});
    expect(await screen.findByRole("dialog", { name: DIALOG })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pas maintenant" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it.each([
    ["à un non-propriétaire", { is_owner: false }],
    ["pour une offre en pause", { status: "PAUSED" }],
    ["pour une offre vendue", { status: "SOLD" }],
    ["pour une offre masquée par la modération", { is_hidden_by_moderation: true }],
  ])("ne propose rien %s", async (_case, overrides) => {
    await openPost(overrides);
    expect(screen.queryByRole("dialog", { name: DIALOG })).not.toBeInTheDocument();
  });
});

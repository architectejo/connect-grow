/** La campagne de dons comme cible de promotion (ECA-08-S5) : écran d'achat, liste publique et espace de l'ONG. */
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Campaigns from "@/pages/Campaigns";
import CampaignsManage from "@/pages/CampaignsManage";
import Promote from "@/pages/Promote";

const state = vi.hoisted(() => ({
  active: {
    type: "ORGANIZATION", id: "o1", name: "Org", orgType: "ONG", role: "OWNER" as string | null, confirmed: true,
    capabilities: ["billing.purchase", "campaign.view_internal", "campaign.edit"] as string[], restrictedCapabilities: [] as string[],
  },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: state.active }),
  useOptionalActiveContext: () => ({ active: state.active }),
}));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const target = { type: "CAMPAIGN", id: "c1", title: "Livres", city_id: null, commune_id: null, date: "2099-01-01T10:00:00Z", promotable: true, allows_category: false };
const pack = { code: "BOOST_7_DEMO", name: "Boost 7 jours", description: "", duration_days: 7, is_demo: true, prices: [{ currency: "USD", amount: "3.00" }], purchasable_currencies: ["USD"] };
const campaign = (id: string, over: Record<string, unknown> = {}) => ({
  id, title: `Campagne ${id}`, status: "ACTIVE", image: null, organization: { id: "o1", display_name: "Org", photo: null },
  goal_amount: "2000.00", currency: "USD", collected_amount: "0.00", donations_count: 0, progress_percent: 0,
  starts_at: null, ends_at: "2099-01-01T10:00:00Z", donations_open: true, ...over,
});
const slot = { sponsored: true, label: "Sponsorisé", promotion_id: "m1", target_type: "CAMPAIGN", target_id: "c9", title: "Puits", image_url: null, date: "2099-01-01T10:00:00Z" };

let answers: Record<string, unknown>;
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  answers = {
    "promotions/packages/": page([pack]),
    "promotions/targets/campaign/c1/": target,
    "promotions/sponsored/": { label: "Sponsorisé", every_n: 5, results: [slot] },
    "campaigns/": page([campaign("c1")]),
    "campaigns/manage/": page([campaign("c1"), campaign("c2", { donations_open: false })]),
  };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    const answer = answers[url];
    if (answer instanceof Error) throw answer;
    return { data: answer ?? page([]) };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const renderAt = (path: string, route: string, element: ReactNode) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path={route} element={element} />
          <Route path="*" element={<p>ailleurs</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
const openPromote = () => renderAt("/promote/campaign/c1", "/promote/:targetType/:id", <Promote />);
const closedByServer = () =>
  Object.assign(new Error("409"), { isAxiosError: true, response: { status: 409, data: { code: "target_type_disabled" } } });

describe("promouvoir une campagne de dons", () => {
  it("sans ville, commune ni catégorie, et achète la cible CAMPAIGN", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } } as never);
    openPromote();
    expect(await screen.findByRole("heading", { name: "Livres" })).toBeInTheDocument();
    expect(screen.getByText(/les dons sont fermés ou que la campagne est clôturée/)).toBeInTheDocument();
    for (const label of ["Ville ciblée", "Commune ciblée", "Catégorie ciblée"]) expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ target_type: "CAMPAIGN", target_id: "c1", city_id: null, commune_id: null, category_id: null });
  });

  it("vente coupée : message du serveur et aucun formulaire de paiement", async () => {
    answers["promotions/targets/campaign/c1/"] = closedByServer();
    openPromote();
    expect(await screen.findByText(/momentanément indisponible/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
  });
});

describe("liste des campagnes", () => {
  it("place l'emplacement « Sponsorisé » en fin de liste courte", async () => {
    renderAt("/campaigns", "/campaigns", <Campaigns />);
    const card = await screen.findByRole("article", { name: "Sponsorisé : Puits" });
    expect(within(card).getByRole("link", { name: "Puits" })).toHaveAttribute("href", "/campaigns/c9");
    expect(within(card).getByText(/Jusqu'au/)).toBeInTheDocument();
    expect(apiClient.get).toHaveBeenCalledWith("promotions/sponsored/", { params: { surface: "campaigns" } });
  });
});

describe("bouton « Promouvoir » de l'espace de l'ONG", () => {
  const open = () => renderAt("/campaigns/manage", "/campaigns/manage", <CampaignsManage />);
  const promoteLinks = () => screen.queryAllByRole("link", { name: /^Promouvoir/ });

  it("seulement sur la campagne qui accepte des dons", async () => {
    open();
    await waitFor(() => expect(promoteLinks()).toHaveLength(1));
    expect(promoteLinks()[0]).toHaveAttribute("href", "/promote/campaign/c1");
  });

  it("absent si la campagne lue n'est pas promouvable", async () => {
    answers["promotions/targets/campaign/c1/"] = { ...target, promotable: false };
    open();
    await screen.findByText("Campagne c2");
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith("promotions/targets/campaign/c1/"));
    expect(promoteLinks()).toHaveLength(0);
  });

  it("absent tant que la vente est coupée", async () => {
    answers["promotions/targets/campaign/c1/"] = closedByServer();
    open();
    await screen.findByText("Campagne c2");
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith("promotions/targets/campaign/c1/"));
    expect(promoteLinks()).toHaveLength(0);
  });
});

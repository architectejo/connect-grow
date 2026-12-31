/** L'offre d'emploi comme cible de promotion (ECA-08-S4) : écran d'achat, liste des emplois et gestion des offres. */
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { OrganizationInternal } from "@/api/types";
import Jobs from "@/pages/Jobs";
import OrganizationJobs from "@/pages/OrganizationJobs";
import Promote from "@/pages/Promote";

const state = vi.hoisted(() => ({
  active: { type: "ORGANIZATION", id: "o1", name: "Org", role: "OWNER" as string | null, confirmed: true, capabilities: ["billing.purchase"] as string[] },
  org: { id: "o1", name: "Org", capabilities: ["job.view_internal", "job.edit"] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: state.active }),
  useOptionalActiveContext: () => ({ active: state.active }),
}));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/organizations/OrganizationPage", () => ({
  OrganizationPage: ({ children }: { children: (o: OrganizationInternal) => ReactNode }) => <>{children(state.org as unknown as OrganizationInternal)}</>,
}));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const target = { type: "JOB", id: "j1", title: "Comptable", city_id: "c1", commune_id: null, date: "2099-01-01T10:00:00Z", promotable: true, allows_category: false };
const pack = { code: "BOOST_7_DEMO", name: "Boost 7 jours", description: "", duration_days: 7, is_demo: true, prices: [{ currency: "USD", amount: "3.00" }], purchasable_currencies: ["USD"] };
const offer = (id: string, status = "PUBLISHED") => ({
  id, title: `Offre ${id}`, contract_type: "CDI", contract_type_label: "CDI", status, is_open: status === "PUBLISHED",
  deadline: "2099-01-01T10:00:00Z", applications_count: 0, city: null, organization: { id: "o1", name: "Org", logo: null }, published_at: null,
});
const slot = { sponsored: true, label: "Sponsorisé", promotion_id: "m1", target_type: "JOB", target_id: "j9", title: "Chauffeur", image_url: null, date: "2099-01-01T10:00:00Z" };

let answers: Record<string, unknown>;
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  state.active = { type: "ORGANIZATION", id: "o1", name: "Org", role: "OWNER", confirmed: true, capabilities: ["billing.purchase"] };
  answers = {
    "promotions/packages/": page([pack]),
    "promotions/targets/job/j1/": target,
    "promotions/sponsored/": { label: "Sponsorisé", every_n: 5, results: [slot] },
    "jobs/offers/": page([offer("j1")]),
  };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url === "jobs/organizations/o1/offers/") return { data: page([offer("j1"), offer("j2", "DRAFT")]) };
    return { data: answers[url] ?? page([]) };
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
const openPromote = () => renderAt("/promote/job/j1", "/promote/:targetType/:id", <Promote />);
const sponsoredCalls = () => vi.mocked(apiClient.get).mock.calls.filter(([url]) => url === "promotions/sponsored/");

describe("promouvoir une offre d'emploi", () => {
  it("sans commune ni catégorie, et achète la cible JOB", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } } as never);
    openPromote();
    expect(await screen.findByRole("heading", { name: "Comptable" })).toBeInTheDocument();
    expect(screen.getByText(/fermée, échue ou supprimée/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Commune ciblée")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Catégorie ciblée")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ target_type: "JOB", target_id: "j1", commune_id: null, category_id: null });
  });

  it("offre non promouvable : aucun formulaire de paiement", async () => {
    answers["promotions/targets/job/j1/"] = { ...target, promotable: false };
    openPromote();
    expect(await screen.findByText(/ouverte aux candidatures/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
  });
});

describe("liste des emplois", () => {
  it("place l'emplacement « Sponsorisé » en fin de liste courte, dans un élément de liste", async () => {
    renderAt("/jobs", "/jobs", <Jobs />);
    const card = await screen.findByRole("article", { name: "Sponsorisé : Chauffeur" });
    expect(within(card).getByRole("link", { name: "Chauffeur" })).toHaveAttribute("href", "/jobs/j9");
    expect(within(card).getByText(/Candidatures jusqu'au/)).toBeInTheDocument();
    const items = screen.getAllByRole("listitem");
    expect(items[items.length - 1]).toContainElement(card);
    expect(apiClient.get).toHaveBeenCalledWith("promotions/sponsored/", { params: { surface: "jobs" } });
  });

  it("filtre par organisation : aucun emplacement demandé", async () => {
    renderAt("/jobs?organization=11111111-1111-4111-8111-111111111111", "/jobs", <Jobs />);
    await screen.findByText("Offre j1");
    expect(sponsoredCalls()).toHaveLength(0);
  });
});

describe("bouton « Promouvoir » de la gestion des offres", () => {
  const open = () => renderAt("/organizations/o1/jobs", "/organizations/:id/jobs", <OrganizationJobs />);
  const promoteLinks = () => screen.queryAllByRole("link", { name: /^Promouvoir/ });

  it("seulement sur l'offre ouverte", async () => {
    open();
    await screen.findByText("Offre j2");
    expect(promoteLinks()).toHaveLength(1);
    expect(promoteLinks()[0]).toHaveAttribute("href", "/promote/job/j1");
  });

  it("absent sans le droit d'achat", async () => {
    state.active = { ...state.active, capabilities: ["billing.view"] };
    open();
    await screen.findByText("Offre j1");
    expect(promoteLinks()).toHaveLength(0);
  });
});

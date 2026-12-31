/** L'événement comme cible de promotion (ECA-08-S3) : écran d'achat et emplacement sur la liste des événements. */
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Promote from "@/pages/Promote";
import { SponsoredResults } from "./SponsoredResults";

const state = vi.hoisted(() => ({
  active: { type: "USER", id: "u1", name: "Rose", role: null as string | null, confirmed: true, capabilities: [] as string[] },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const target = { type: "EVENT", id: "e1", title: "Concert", city_id: "c1", commune_id: "k1", date: "2027-01-10T17:00:00Z", promotable: true, allows_category: false };
const pack = { code: "BOOST_7_DEMO", name: "Boost 7 jours", description: "", duration_days: 7, is_demo: true, prices: [{ currency: "USD", amount: "3.00" }], purchasable_currencies: ["USD"] };

let answers: Record<string, unknown>;
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  answers = { "promotions/packages/": page([pack]), "promotions/targets/event/e1/": target };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    const answer = answers[url];
    if (answer instanceof Error) throw answer;
    return { data: answer ?? page([]) };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const wrap = (element: ReactNode, path = "/promote/event/e1") =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/promote/:targetType/:id" element={element} />
          <Route path="*" element={<p>ailleurs</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe("promouvoir un événement", () => {
  it("affiche l'événement, avertit de la fin de diffusion, sans catégorie, et achète la cible EVENT", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1" } } as never);
    wrap(<Promote />);
    expect(await screen.findByRole("heading", { name: "Concert" })).toBeInTheDocument();
    expect(screen.getByText(/dès qu'il est terminé, annulé ou supprimé/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Catégorie ciblée")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Numéro Mobile Money"), { target: { value: "+243810000001" } });
    fireEvent.click(screen.getByRole("button", { name: "Demander le paiement" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ target_type: "EVENT", target_id: "e1", category_id: null });
  });

  it("événement non promouvable : aucun formulaire de paiement", async () => {
    answers["promotions/targets/event/e1/"] = { ...target, promotable: false };
    wrap(<Promote />);
    expect(await screen.findByText(/il doit être publié, visible et non terminé/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
  });

  it("promotion des événements coupée : le refus du serveur est expliqué", async () => {
    answers["promotions/targets/event/e1/"] = Object.assign(new Error("409"), {
      response: { status: 409, data: { code: "target_type_disabled" } },
    });
    wrap(<Promote />);
    expect(await screen.findByText(/momentanément indisponible/)).toBeInTheDocument();
  });
});

describe("emplacement sur la liste des événements", () => {
  it("demande la surface « events » et mène à la fiche, sous le libellé « Sponsorisé »", async () => {
    answers["promotions/sponsored/"] = {
      label: "Sponsorisé",
      every_n: 5,
      results: [{ sponsored: true, label: "Sponsorisé", promotion_id: "m1", target_type: "EVENT", target_id: "e1", title: "Concert", image_url: null, date: "2027-01-10T17:00:00Z" }],
    };
    wrap(
      <SponsoredResults surface="events" items={[{ id: "o1" }]} excludeIds={[]} city="c1" complete>
        {(item) => <p>{item.id}</p>}
      </SponsoredResults>,
    );
    const card = await screen.findByRole("article", { name: "Sponsorisé : Concert" });
    expect(within(card).getByRole("link", { name: "Concert" })).toHaveAttribute("href", "/events/e1");
    expect(within(card).getByText("Événement")).toBeInTheDocument();
    expect(apiClient.get).toHaveBeenCalledWith("promotions/sponsored/", { params: { surface: "events", city: "c1" } });
  });
});

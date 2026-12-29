import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { toast } from "sonner";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { EntitlementCapability, OrganizationInternal } from "@/api/types";
import identity from "@/api/__fixtures__/backend-identity.json";
import { OrganizationAnnouncerProvider } from "@/components/organizations/organization-announcer";
import Billing from "@/pages/Billing";
import Dashboard from "@/pages/Dashboard";
import OrganizationTeam from "@/pages/OrganizationTeam";
import PostEditor from "@/pages/PostEditor";
import Promote from "@/pages/Promote";
import Trash from "@/pages/Trash";
import { QUOTA_SUMMARY_KEY } from "@/lib/quota";
import { POST_DRAFT_KEY } from "@/lib/tokens";

const state = vi.hoisted(() => ({
  active: { type: "USER", id: "u1", name: "Rose", role: null as string | null, confirmed: true, capabilities: [] as string[] },
  org: null as unknown,
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { id: "u1", full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: state.active, contexts: [], unavailable: [], isLoading: false, leaveActive: vi.fn(), switchToPersonal: vi.fn() }),
  useCan: (capability: string) => state.active.capabilities.includes(capability),
}));
vi.mock("@/components/layout/AccountShell", () => ({
  AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main>,
  RequireAuth: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/organizations/OrganizationPage", () => ({
  OrganizationPage: ({ children }: { children: (org: unknown) => ReactNode }) => <OrganizationAnnouncerProvider>{children(state.org)}</OrganizationAnnouncerProvider>,
}));
vi.mock("@/components/dashboard/ViewsChart", () => ({ ViewsChart: () => null }));
vi.mock("@/components/dashboard/ReceivedRevealsSection", () => ({ ReceivedRevealsSection: () => null }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("@/hooks/use-features", () => ({ useFeatures: () => ({ exchangeEnabled: false }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }));
// jsdom ne sait pas compresser une image
vi.mock("@/lib/image", async (original) => ({ ...(await original<typeof import("@/lib/image")>()), compressImage: async (file: File) => file }));

// Machine de développement lente : délais propres à ce fichier
vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const ORG = "11111111-1111-4111-8111-111111111111";
const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const line = (code: string, over: Partial<EntitlementCapability> = {}): EntitlementCapability => ({
  code,
  label: code,
  limit_type: "COUNT",
  limit: 10,
  unlimited: false,
  level: null,
  used: 7,
  enforced: true,
  upgrade_available: true,
  ...over,
});
const summaryOf = (capabilities: EntitlementCapability[], scope: "full" | "limited" = "full", holder = "u1") => ({
  holder: { type: holder === "u1" ? "USER" : "ORGANIZATION", id: holder },
  scope,
  capabilities,
});
const denied = (capability: string, limit: number, used: number) => ({
  response: {
    status: 403,
    data: { detail: "Détail serveur", code: "DENY_ENTITLEMENT", entitlement: { capability, reason: "limit_reached", limit, used, upgrade_available: true } },
    headers: {},
  },
});

let answers: Record<string, unknown>;
let get: ReturnType<typeof vi.spyOn>;
const summaryCalls = () => get.mock.calls.filter(([url]) => url === "entitlements/summary/");

beforeAll(async () => {
  window.HTMLElement.prototype.scrollIntoView = () => {};
  await import("@/components/team/InviteDialog");
});
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  state.active = { type: "USER", id: "u1", name: "Rose", role: null, confirmed: true, capabilities: ["offer.publish", "offer.view_internal", "offer.edit", "offer.delete", "stats.view"] };
  answers = {};
  get = vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    const answer = answers[url];
    if (answer instanceof Error) throw answer;
    return { data: answer ?? page([]) };
  }) as never);
  vi.mocked(toast.info).mockClear();
  vi.mocked(toast.error).mockClear();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const renderAt = (path: string, route: string, element: ReactNode) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={client}>
        <Routes>
          <Route path={route} element={element} />
          <Route path="*" element={<p>ailleurs</p>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return client;
};

const describedText = (element: HTMLElement) =>
  (element.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");

describe("tableau de bord : quota d'offres actives", () => {
  const open = () => renderAt("/dashboard", "/dashboard", <Dashboard />);
  const listing = (over: Partial<EntitlementCapability>, scope: "full" | "limited" = "full") => {
    answers["entitlements/summary/"] = summaryOf([line("CAP-PUB-LISTING", over)], scope);
  };

  it("sous la limite : jauge lisible, publication possible", async () => {
    listing({});
    open();
    expect(await screen.findByText("7 sur 10 offres actives")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Nouvelle annonce/ })).toHaveAttribute("href", "/create-post");
    expect(screen.queryByText(/Votre formule inclut/)).not.toBeInTheDocument();
  });

  it("à la limite : boutons visibles, désactivés et expliqués ; lien discret vers les formules", async () => {
    listing({ used: 10 });
    open();
    expect(await screen.findByText("10 sur 10 offres actives")).toBeInTheDocument();
    for (const name of [/Nouvelle annonce/, /Publier ma première annonce/]) {
      const button = await screen.findByRole("button", { name });
      expect(button).toBeDisabled();
      expect(describedText(button)).toContain("Votre formule inclut 10 offres actives.");
    }
    expect(screen.getByRole("link", { name: "Consulter les formules" })).toHaveAttribute("href", "/plans");
    expect(screen.queryByRole("link", { name: /Nouvelle annonce/ })).not.toBeInTheDocument();
  });

  it("au-dessus de la limite : rien n'est retiré, seul l'ajout est impossible", async () => {
    listing({ used: 12 });
    open();
    expect(await screen.findByText(/Vous avez 12 offres actives pour 10 incluses\. Vos offres restent en ligne/)).toBeInTheDocument();
  });

  it("organisation sans droit de facturation : pas de lien, renvoi vers l'Administrateur principal", async () => {
    state.active = { ...state.active, type: "ORGANIZATION", id: ORG, role: "EDITOR" };
    listing({ used: 10 }, "limited");
    open();
    expect(await screen.findByText("Contactez l'Administrateur principal de l'organisation.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Consulter les formules" })).not.toBeInTheDocument();
  });

  it("illimité : aucun blocage", async () => {
    listing({ unlimited: true, limit: null, used: 80 });
    open();
    expect(await screen.findByText("80 offres actives, sans limite dans votre formule.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Nouvelle annonce/ })).toBeInTheDocument();
  });

  it("quota non appliqué (enforced faux) : ni jauge ni blocage", async () => {
    listing({ used: 12, enforced: false });
    open();
    await waitFor(() => expect(summaryCalls().length).toBeGreaterThan(0));
    await waitFor(() => expect(screen.queryByRole("status", { name: /utilisation de votre formule/ })).not.toBeInTheDocument());
    expect(screen.queryByText(/sur 10 offres/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Nouvelle annonce/ })).toBeInTheDocument();
  });

  it("récapitulatif en erreur : rien n'est bloqué, « Réessayer » proposé", async () => {
    answers["entitlements/summary/"] = new Error("500");
    open();
    expect(await screen.findByText("L'utilisation de votre formule ne peut pas être affichée pour le moment.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Nouvelle annonce/ })).toBeInTheDocument();
    const before = summaryCalls().length;
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => expect(summaryCalls().length).toBeGreaterThan(before));
  });
});

describe("corbeille et éditeur", () => {
  const trashed = { id: "p1", title: "Vélo", price: "20.00", currency: "USD", is_quote_only: false, main_image: null };

  it("restauration refusée : message neutre du quota, récapitulatif rafraîchi", async () => {
    answers["marketplace/posts/trash/"] = [trashed];
    answers["entitlements/summary/"] = summaryOf([line("CAP-PUB-LISTING", { used: 9 })]);
    vi.spyOn(apiClient, "post").mockRejectedValue(denied("CAP-PUB-LISTING", 10, 10));
    renderAt("/trash", "/trash", <Trash />);
    const restore = await screen.findByRole("button", { name: /Restaurer/ });
    await waitFor(() => expect(summaryCalls().length).toBe(1));
    fireEvent.click(restore);
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(expect.stringContaining("Votre formule inclut 10 offres actives.")));
    expect(toast.error).not.toHaveBeenCalled();
    await waitFor(() => expect(summaryCalls().length).toBeGreaterThan(1));
  });

  it("corbeille à la limite : l'explication précède le clic, sans désactiver la restauration", async () => {
    answers["marketplace/posts/trash/"] = [trashed];
    answers["entitlements/summary/"] = summaryOf([line("CAP-PUB-LISTING", { used: 10 })]);
    renderAt("/trash", "/trash", <Trash />);
    expect(await screen.findByText(/ne peut pas être restaurée/)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Restaurer/ })).toBeEnabled();
  });

  it("nouvelle offre à la limite : annoncé dès la première étape", async () => {
    answers["entitlements/summary/"] = summaryOf([line("CAP-PUB-LISTING", { used: 10 })]);
    answers["marketplace/categories/"] = [];
    answers["marketplace/cities/"] = [];
    renderAt("/create-post", "/create-post", <PostEditor />);
    expect(await screen.findByText(/Votre formule inclut 10 offres actives\./)).toBeInTheDocument();
  });
});

describe("éditeur : publication", () => {
  const openPreview = async () => {
    localStorage.setItem(
      POST_DRAFT_KEY,
      JSON.stringify({
        userId: "u1:USER:u1",
        values: { post_type: "SERVICE", category: "c1", title: "Réparation de plomberie", description: "Intervention rapide dans toute la ville.", is_quote_only: true, price: "", commune: "k1" },
      }),
    );
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:photo", revokeObjectURL: () => {} }));
    answers["marketplace/categories/"] = [];
    answers["marketplace/cities/"] = [];
    answers["entitlements/summary/"] = summaryOf([line("CAP-PUB-LISTING", { used: 9 })]);
    renderAt("/create-post", "/create-post", <PostEditor />);
    await waitFor(() => expect(summaryCalls().length).toBe(1));
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [new File(["x"], "a.jpg", { type: "image/jpeg" })] } });
    await screen.findAllByRole("img");
    for (let step = 0; step < 5 && !screen.queryByRole("button", { name: /Publier/ }); step += 1) {
      fireEvent.click(screen.getByRole("button", { name: /Continuer/ }));
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    return screen.findByRole("button", { name: /Publier/ });
  };
  afterEach(() => localStorage.clear());

  it("refus à la publication : le texte du quota une seule fois, décrit le bouton bloqué", async () => {
    const publish = await openPreview();
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      answers["entitlements/summary/"] = summaryOf([line("CAP-PUB-LISTING", { used: 10 })]);
      throw denied("CAP-PUB-LISTING", 10, 10);
    });
    fireEvent.click(publish);
    await waitFor(() => expect(screen.getByRole("button", { name: /Publier/ })).toBeDisabled());
    expect(screen.getAllByText(/Votre formule inclut 10 offres actives\./)).toHaveLength(1);
    expect(describedText(screen.getByRole("button", { name: /Publier/ }))).toContain("Votre formule inclut 10 offres actives.");
  });

  it("publication réussie : le récapitulatif est marqué périmé sans être relu sur la page quittée", async () => {
    const publish = await openPreview();
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "p9" } });
    fireEvent.click(publish);
    await screen.findByText("ailleurs");
    expect(summaryCalls()).toHaveLength(1);
  });
});

describe("page Équipe : quota de membres", () => {
  const owner = { ...(identity.organization_internal_owner as unknown as OrganizationInternal), id: ORG };
  const open = (used: number, limit = 3) => {
    state.org = owner;
    answers[`accounts/organizations/${ORG}/members/`] = page([
      { membership_id: "m1", display_name: "Marie K.", role: owner.my_role, joined_at: "2026-09-09T08:00:00Z", is_self: true, is_last_effective_owner: null },
    ]);
    answers["entitlements/summary/"] = summaryOf([line("CAP-TEAM-MEMBER", { used, limit })], "full", ORG);
    renderAt("/team", "/team", <OrganizationTeam />);
  };

  it("lit le récapitulatif de l'organisation de la page et désactive « Inviter » à la limite", async () => {
    open(3);
    expect(await screen.findByText("3 sur 3 membres d'équipe")).toBeInTheDocument();
    const invite = screen.getByRole("button", { name: "Inviter une personne" });
    expect(invite).toBeDisabled();
    expect(describedText(invite)).toContain("Votre équipe a atteint le nombre de membres de sa formule (3 sur 3).");
    expect(summaryCalls()[0][1]).toEqual({ headers: { "X-Context": `ORGANIZATION:${ORG}` } });
  });

  it("autre profil actif : pas de lien vers les formules, qui iraient à ce profil", async () => {
    open(3);
    expect(await screen.findByText("Sélectionnez le profil de l'organisation pour consulter les formules.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Consulter les formules" })).not.toBeInTheDocument();
  });

  it("profil de l'organisation actif : le lien vers les formules est proposé", async () => {
    state.active = { ...state.active, type: "ORGANIZATION", id: ORG, role: owner.my_role };
    open(3);
    expect(await screen.findByRole("link", { name: "Consulter les formules" })).toHaveAttribute("href", "/plans");
    expect(screen.queryByText(/Sélectionnez le profil/)).not.toBeInTheDocument();
  });

  it("refus reçu à l'envoi (onglet périmé) : même texte, envoi bloqué, jauge relue", async () => {
    open(2);
    expect(await screen.findByText("2 sur 3 membres d'équipe")).toBeInTheDocument();
    vi.spyOn(apiClient, "post").mockRejectedValue(denied("CAP-TEAM-MEMBER", 3, 3));
    fireEvent.click(screen.getByRole("button", { name: "Inviter une personne" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getAllByRole("radio")[0]);
    fireEvent.click(within(dialog).getByRole("button", { name: /Créer/ }));
    expect(await within(dialog).findByText("Votre équipe a atteint le nombre de membres de sa formule (3 sur 3).")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /Créer/ })).toBeDisabled();
    await waitFor(() => expect(summaryCalls().length).toBeGreaterThan(1));
  });
});

describe("écran de promotion : crédits", () => {
  const boost = (creditCost: number | null) => ({
    code: "BOOST_7_DEMO",
    name: "Boost 7 jours",
    duration_days: 7,
    prices: [{ currency: "USD", amount: "3.00" }],
    purchasable_currencies: ["USD"],
    credit_cost: creditCost,
  });
  const credits = (over: Partial<EntitlementCapability>) => {
    answers["entitlements/summary/"] = summaryOf([line("CAP-PROMO-CREDIT", { limit: 2, used: 0, remaining: 2, ...over })]);
  };
  const open = () => renderAt("/promote/offer/o1", "/promote/:targetType/:id", <Promote />);

  it("formule sans coût en crédits : paiement seul", async () => {
    answers["promotions/packages/"] = page([boost(null)]);
    credits({});
    open();
    expect(await screen.findByLabelText("Numéro Mobile Money")).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /crédit/ })).not.toBeInTheDocument();
  });

  it("solde et échéance, puis achat par crédit sans numéro, toujours « Sponsorisé »", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ resets_at: "2027-01-12T10:00:00Z" });
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "m1", status: "ACTIVE", funding: "CREDIT", payment: null } });
    open();
    expect(await screen.findByText(/2 crédits de promotion, valables jusqu'au 12 janvier/)).toBeInTheDocument();
    expect(screen.getByText("Sponsorisé")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 1 crédit" }));
    expect(screen.queryByLabelText("Numéro Mobile Money")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Utiliser 1 crédit" }));
    await screen.findByText("ailleurs");
    expect(post).toHaveBeenCalledWith(
      "promotions/",
      { target_type: "OFFER", target_id: "o1", package_code: "BOOST_7_DEMO", city_id: null, commune_id: null, category_id: null, funding: "CREDIT", currency: "USD" },
      { headers: { "Idempotency-Key": expect.any(String) } },
    );
  });

  it("sans plan payant (limit 0, LIMIT_REACHED) : « Payer » seul, mention discrète des formules, aucune alerte", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ limit: 0, used: 0, remaining: 0, ui_state: "LIMIT_REACHED" });
    open();
    expect(await screen.findByText(/Certaines formules incluent des crédits de promotion/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Consulter les formules" })).toHaveAttribute("href", "/plans");
    expect(screen.queryByRole("radio", { name: /crédit/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /crédit/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/atteint|utilisé tous|n'inclut pas/)).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Numéro Mobile Money")).toBeEnabled();
  });

  it("sans crédit ni formule supérieure : rien n'est ajouté à l'écran de paiement", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ limit: 0, used: 0, remaining: 0, upgrade_available: false });
    open();
    expect(await screen.findByLabelText("Numéro Mobile Money")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("status", { name: /utilisation de votre formule/ })).not.toBeInTheDocument());
    expect(screen.queryByText(/crédit/i)).not.toBeInTheDocument();
  });

  it("crédits répartis sur plusieurs plans : le solde total active le bouton, seule la première échéance est annoncée", async () => {
    answers["promotions/packages/"] = page([boost(3)]);
    answers["entitlements/summary/"] = {
      ...summaryOf([line("CAP-PROMO-CREDIT", { limit: 7, used: 4, remaining: 3, resets_at: "2027-01-12T10:00:00Z" })]),
      current_entitlements: [{ id: "e1" }, { id: "e2" }],
    };
    open();
    expect(await screen.findByText(/3 crédits de promotion\. Première échéance : 12 janvier/)).toBeInTheDocument();
    expect(screen.queryByText(/valables jusqu'au/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 3 crédits" }));
    expect(screen.getByRole("button", { name: "Utiliser 3 crédits" })).toBeEnabled();
  });

  it("solde inférieur au coût de la formule : option désactivée et expliquée", async () => {
    answers["promotions/packages/"] = page([boost(3)]);
    credits({ limit: 5, used: 3, remaining: 2 });
    open();
    expect(await screen.findByText("Vos crédits de promotion restants ne suffisent pas pour cette formule.")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Utiliser 3 crédits" })).toBeDisabled();
  });

  it("liste des promotions : « Crédit du plan » à la place d'un montant nul, toujours « Sponsorisé »", async () => {
    answers["promotions/"] = page([
      {
        id: "m1",
        status: "ACTIVE",
        status_reason: "",
        target: { type: "ORGANIZATION", id: ORG },
        package: { code: "BOOST_7_DEMO", name: "Boost 7 jours", duration_days: 7 },
        currency: "USD",
        price_paid: "0.00",
        city_id: null,
        commune_id: null,
        category_id: null,
        starts_at: "2026-12-26T10:00:00Z",
        ends_at: "2027-01-02T10:00:00Z",
        created_at: "2026-12-26T10:00:00Z",
        payment: null,
        funding: "CREDIT",
      },
    ]);
    renderAt("/billing?tab=promotions", "/billing", <Billing />);
    expect(await screen.findByText(/Crédit du plan/)).toBeInTheDocument();
    expect(screen.getByText("Sponsorisé")).toBeInTheDocument();
    expect(screen.queryByText(/0([,.]00)?\s*\$/)).not.toBeInTheDocument();
  });

  it("crédits tous utilisés : option visible, désactivée et expliquée ; le paiement reste possible", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ limit: 2, used: 2, remaining: 0 });
    open();
    expect(await screen.findByText("Vous avez utilisé tous les crédits de promotion de votre formule.")).toBeInTheDocument();
    const option = screen.getByRole("radio", { name: "Utiliser 1 crédit" });
    expect(option).toBeDisabled();
    expect(describedText(option)).toContain("utilisé tous les crédits");
    expect(screen.getByLabelText("Numéro Mobile Money")).toBeEnabled();
  });

  it("droit disparu entre-temps (refus puis limit 0) : le texte du refus reste affiché, sans alerte rouge", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ used: 1, remaining: 1 });
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      credits({ limit: 0, used: 0, remaining: 0 });
      throw denied("CAP-PROMO-CREDIT", 0, 0);
    });
    open();
    await screen.findByText(/1 crédit de promotion disponible/);
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 1 crédit" }));
    fireEvent.click(screen.getByRole("button", { name: "Utiliser 1 crédit" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Utiliser 1 crédit" })).toBeDisabled());
    expect(screen.getByRole("alert")).toHaveTextContent("Votre formule n'inclut pas de crédit de promotion.");
    fireEvent.click(screen.getByRole("radio", { name: /^Payer/ }));
    expect(screen.getByLabelText("Numéro Mobile Money")).toBeEnabled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("réponse perdue avec le dernier crédit : « Utiliser 1 crédit » reste possible, avec la même clé", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ used: 1, remaining: 1 });
    const post = vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true });
    const client = open();
    await screen.findByText(/1 crédit de promotion disponible/);
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 1 crédit" }));
    fireEvent.click(screen.getByRole("button", { name: "Utiliser 1 crédit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("La réponse n'est pas arrivée.");
    // Le serveur avait bien pris le crédit : le récapitulatif relu dit 0
    credits({ used: 2, remaining: 0 });
    await client.invalidateQueries({ queryKey: QUOTA_SUMMARY_KEY });
    await screen.findByText("Vous avez utilisé tous les crédits de promotion de votre formule.");
    const retry = screen.getByRole("button", { name: "Utiliser 1 crédit" });
    expect(retry).toBeEnabled();
    expect(screen.getByRole("radio", { name: "Utiliser 1 crédit" })).toBeEnabled();
    fireEvent.click(retry);
    await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
    expect(post.mock.calls[1][2]).toEqual(post.mock.calls[0][2]);
  });

  it("changement de formule : le refus disparaît et « Payer » revient si le crédit ne suffit plus", async () => {
    answers["promotions/packages/"] = page([boost(1), { ...boost(3), code: "BOOST_30_DEMO", name: "Boost 30 jours" }]);
    credits({ limit: 4, used: 2, remaining: 2 });
    vi.spyOn(apiClient, "post").mockRejectedValue(denied("CAP-PROMO-CREDIT", 4, 4));
    open();
    await screen.findByText(/2 crédits de promotion disponibles/);
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 1 crédit" }));
    fireEvent.click(screen.getByRole("button", { name: "Utiliser 1 crédit" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /Boost 30 jours/ }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^Payer/ })).toBeChecked();
    expect(screen.getByLabelText("Numéro Mobile Money")).toBeEnabled();
    fireEvent.click(screen.getByRole("radio", { name: /Boost 7 jours/ }));
    expect(screen.getByRole("radio", { name: /^Payer/ })).toBeChecked();
  });

  it("refus DENY_ENTITLEMENT : texte du quota et récapitulatif relu", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    credits({ used: 1, remaining: 1 });
    vi.spyOn(apiClient, "post").mockRejectedValue(denied("CAP-PROMO-CREDIT", 2, 2));
    open();
    await screen.findByText(/1 crédit de promotion disponible/);
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 1 crédit" }));
    fireEvent.click(screen.getByRole("button", { name: "Utiliser 1 crédit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Vous avez utilisé tous les crédits de promotion de votre formule.");
    await waitFor(() => expect(summaryCalls().length).toBeGreaterThan(1));
  });

  it("récapitulatif en erreur : le crédit reste proposé, le serveur décide", async () => {
    answers["promotions/packages/"] = page([boost(1)]);
    answers["entitlements/summary/"] = new Error("500");
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 409, data: { code: "package_not_creditable" }, headers: {} } });
    open();
    await screen.findByText("L'utilisation de votre formule ne peut pas être affichée pour le moment.");
    fireEvent.click(screen.getByRole("radio", { name: "Utiliser 1 crédit" }));
    fireEvent.click(screen.getByRole("button", { name: "Utiliser 1 crédit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("ne peut pas être financée par un crédit");
  });
});

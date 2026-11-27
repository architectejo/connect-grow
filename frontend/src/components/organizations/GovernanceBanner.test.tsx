import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { AvailableContext, OrganizationGovernance, OrganizationInternal } from "@/api/types";
import identity from "@/api/__fixtures__/backend-identity.json";
import fr from "@/i18n/locales/fr";
import Profiles from "@/pages/Profiles";
import { PageHeader } from "@/components/common";
import { GovernanceBadges, GovernanceBanner } from "./GovernanceBanner";
import { OrganizationPage, type OrganizationSection } from "./OrganizationPage";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u1", full_name: "Compte Test" }, isAuthenticated: true }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
const ctx = vi.hoisted(() => ({ value: undefined as unknown }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useOptionalActiveContext: () => undefined,
  useActiveContext: () => ctx.value,
}));
// Sections de `/profiles` sans lien avec la gouvernance : hors de ce test
vi.mock("@/components/profiles/AwaitingMembershipsSection", () => ({ AwaitingMembershipsSection: () => null }));
vi.mock("@/components/profiles/UnavailableOrganizationsSection", () => ({ UnavailableOrganizationsSection: () => null }));
vi.mock("@/components/profiles/LegacyOrgNotice", () => ({ LegacyOrgNotice: () => null }));
vi.mock("@/components/profiles/ProviderDialog", () => ({ ProviderDialog: () => null }));
vi.mock("@/hooks/use-provider", () => ({
  useProvider: () => ({ data: null, isLoading: false, isError: false }),
  useActivateProvider: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useArchiveProvider: () => ({ mutateAsync: vi.fn(), isPending: false }),
}));

afterEach(() => vi.restoreAllMocks());

const REVIEW: OrganizationGovernance = { primary_admin_state: "OK", under_review: true };
const OK: OrganizationGovernance = { primary_admin_state: "OK", under_review: false };
const owner = identity.organization_internal_owner as unknown as OrganizationInternal;

/** Aucun chiffre dans les textes de gouvernance (seuils internes jamais affichés, Q22). */
const noDigit = (text: string | null) => expect(text ?? "").not.toMatch(/\d/);

describe("GovernanceBanner (E18, état « en cours d'examen »)", () => {
  it("under_review : titre en gras (pas un titre de document) et texte de la spec, sans rôle vivant ni chiffre", () => {
    render(<GovernanceBanner governance={REVIEW} />);
    const banner = screen.getByTestId("governance-review");
    expect(banner).not.toHaveAttribute("role");
    expect(banner).not.toHaveAttribute("aria-live");
    expect(within(banner).getByText("Organisation en cours d'examen")).toHaveClass("font-semibold");
    expect(within(banner).queryByRole("heading")).not.toBeInTheDocument();
    expect(banner).toHaveTextContent(fr.governance.review.body);
    noDigit(banner.textContent);
    // Aucun bouton de fermeture : l'état persiste tant que le serveur le renvoie
    expect(within(banner).queryByRole("button")).not.toBeInTheDocument();
  });

  it("pas de revue, ou governance absent (serveur antérieur à B8) : rien n'est rendu", () => {
    const { container, rerender } = render(<GovernanceBanner governance={OK} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<GovernanceBanner governance={undefined} />);
    expect(container).toBeEmptyDOMElement();
    // L'état « administration à régulariser » est livré par F6 : rien pour l'instant
    rerender(<GovernanceBanner governance={{ primary_admin_state: "MISSING", under_review: false }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("badge « En cours d'examen » seulement en revue", () => {
    const { container, rerender } = render(<GovernanceBadges governance={REVIEW} />);
    expect(screen.getByText("En cours d'examen")).toBeInTheDocument();
    noDigit(container.textContent);
    rerender(<GovernanceBadges governance={OK} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<GovernanceBadges />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("OrganizationPage : bannière sur toutes les sections", () => {
  const renderSection = (section: OrganizationSection, governance?: OrganizationGovernance) => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...owner, governance } });
    return render(
      <MemoryRouter initialEntries={[`/organizations/${owner.id}`]}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <Routes>
            <Route path="/organizations/:id" element={<OrganizationPage section={section}>{() => (
              <>
                <PageHeader title={fr.team.title} />
                <p>Contenu de la section</p>
              </>
            )}</OrganizationPage>} />
          </Routes>
        </QueryClientProvider>
      </MemoryRouter>,
    );
  };

  it.each<OrganizationSection>(["overview", "profile", "verification", "team"])("section %s : bannière au-dessus du sous-menu", async (section) => {
    renderSection(section, REVIEW);
    expect(await screen.findByText("Contenu de la section")).toBeInTheDocument();
    const banner = screen.getByTestId("governance-review");
    const nav = screen.getByRole("navigation");
    expect(banner.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Une seule bannière, aucune région vivante ajoutée
    expect(screen.getAllByTestId("governance-review")).toHaveLength(1);
    expect(document.querySelectorAll("[aria-live]")).toHaveLength(0);
  });

  it("organisation en revue : le premier titre du document est le h1 de la section", async () => {
    renderSection("team", REVIEW);
    // Contenu réel d'une section : PageHeader (h1) rendu par la section, après la bannière et le sous-menu
    await screen.findByText("Contenu de la section");
    expect(screen.getByTestId("governance-review")).toBeInTheDocument();
    const headings = screen.getAllByRole("heading");
    expect(headings[0].tagName).toBe("H1");
    expect(headings[0]).toHaveTextContent("Équipe");
  });

  it("organisation hors revue : aucune bannière", async () => {
    renderSection("overview", OK);
    expect(await screen.findByText("Contenu de la section")).toBeInTheDocument();
    expect(screen.queryByText("Organisation en cours d'examen")).not.toBeInTheDocument();
  });
});

describe("/profiles : badge de revue sur la carte d'organisation", () => {
  const org = (id: string, name: string, governance?: OrganizationGovernance): AvailableContext => ({
    type: "ORGANIZATION",
    id,
    name,
    role: "OWNER",
    org_type: "ONG",
    photo: null,
    capabilities: [],
    migrated_from_business: false,
    status: "ACTIVE",
    ...(governance ? { governance } : {}),
  });

  it("badge sur la seule organisation en revue, aucun chiffre de seuil dans la page", () => {
    const personal: AvailableContext = { type: "USER", id: "u1", name: "Compte Test", role: null, org_type: null, photo: null, capabilities: [], migrated_from_business: false, status: "ACTIVE" };
    const contexts = [
      personal,
      org("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Aide Kin", REVIEW),
      org("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Atelier Gombe", OK),
      org("cccccccc-cccc-4ccc-8ccc-cccccccccccc", "Ancienne Asbl"),
    ];
    ctx.value = { contexts, unavailable: [], active: personal, setActive: vi.fn(), switchToPersonal: vi.fn(), isLoading: false, isError: false, refetch: vi.fn() };
    render(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient()}>
          <Profiles />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    const cardOf = (name: string) => screen.getByRole("link", { name: new RegExp(name) }).closest("article") as HTMLElement;
    expect(within(cardOf("Aide Kin")).getByText("En cours d'examen")).toBeInTheDocument();
    expect(within(cardOf("Atelier Gombe")).queryByText("En cours d'examen")).not.toBeInTheDocument();
    expect(within(cardOf("Ancienne Asbl")).queryByText("En cours d'examen")).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/maximal|plafond|\d+ organisations?/i);
  });
});

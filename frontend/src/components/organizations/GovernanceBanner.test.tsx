import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { AvailableContext, OrganizationGovernance, OrganizationInternal } from "@/api/types";
import identity from "@/api/__fixtures__/backend-identity.json";
import { organizationKeys } from "@/hooks/use-organizations";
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
const MISSING: OrganizationGovernance = { primary_admin_state: "MISSING", under_review: false };
const BOTH: OrganizationGovernance = { primary_admin_state: "MISSING", under_review: true };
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
  });

  it("MISSING : titre en gras, texte du contrat, ni lien, ni bouton, ni promesse de promotion", () => {
    const { container } = render(<GovernanceBanner governance={MISSING} />);
    const banner = screen.getByTestId("governance-missing");
    expect(banner).not.toHaveAttribute("role");
    expect(within(banner).getByText("Administration à régulariser")).toHaveClass("font-semibold");
    expect(within(banner).queryByRole("heading")).not.toBeInTheDocument();
    expect(banner).toHaveTextContent(
      "Cette organisation n'a plus d'administrateur principal actif. Son administration doit être régularisée. Elle n'apparaît plus publiquement en attendant.",
    );
    expect(screen.queryByTestId("governance-review")).not.toBeInTheDocument();
    expect(container.querySelector("a, button")).toBeNull();
    expect(container.textContent).not.toMatch(/promu|promouvoir|contactez|support|Comment régulariser|réactiv/i);
    noDigit(container.textContent);
  });

  it("cumul : « administration à régulariser » au-dessus de « en cours d'examen »", () => {
    render(<GovernanceBanner governance={BOTH} />);
    const missing = screen.getByTestId("governance-missing");
    const review = screen.getByTestId("governance-review");
    expect(missing.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(document.querySelectorAll("[aria-live]")).toHaveLength(0);
  });

  it("états du seul serveur : OK sans revue ne rend rien", () => {
    const { container } = render(<GovernanceBanner governance={OK} />);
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

  it("badge « Administration à régulariser » seul, puis cumulé (ordre : régulariser, examen), sans lien", () => {
    const { container, rerender } = render(<GovernanceBadges governance={MISSING} />);
    expect(screen.getByText("Administration à régulariser")).toBeInTheDocument();
    expect(screen.queryByText("En cours d'examen")).not.toBeInTheDocument();
    expect(container.querySelector("a, button")).toBeNull();
    rerender(<GovernanceBadges governance={BOTH} />);
    const texts = Array.from(container.children).map((c) => c.textContent);
    expect(texts).toEqual(["Administration à régulariser", "En cours d'examen"]);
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
    // Une seule bannière ; elle n'ajoute aucune région vivante : seule la région unique de la page d'organisation existe (spec L1-17 §13)
    expect(screen.getAllByTestId("governance-review")).toHaveLength(1);
    expect(document.querySelectorAll("[aria-live]")).toHaveLength(1);
    expect(banner.closest("[aria-live]")).toBeNull();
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

  it("administration à régulariser : bannière sur la section, cumul ordonné avec la revue", async () => {
    renderSection("overview", MISSING);
    expect(await screen.findByText("Contenu de la section")).toBeInTheDocument();
    expect(screen.getByTestId("governance-missing")).toBeInTheDocument();
    expect(screen.queryByTestId("governance-review")).not.toBeInTheDocument();
  });

  it("cumul sur la page : régulariser avant examen, tous deux avant le sous-menu", async () => {
    renderSection("team", BOTH);
    expect(await screen.findByText("Contenu de la section")).toBeInTheDocument();
    const missing = screen.getByTestId("governance-missing");
    const review = screen.getByTestId("governance-review");
    const nav = screen.getByRole("navigation");
    expect(missing.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(review.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("organisation hors revue : aucune bannière", async () => {
    renderSection("overview", OK);
    expect(await screen.findByText("Contenu de la section")).toBeInTheDocument();
    expect(screen.queryByText("Organisation en cours d'examen")).not.toBeInTheDocument();
    expect(screen.queryByText("Administration à régulariser")).not.toBeInTheDocument();
  });
});

describe("OrganizationPage : changement d'organisation (audit F6)", () => {
  const A = { ...owner, id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", name: "Org A" };
  const B = { ...owner, id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", name: "Org B" };

  /** Contenu à état local : une fenêtre ouverte et un champ saisi, comme les dialogues de l'équipe. */
  function Section() {
    const [open, setOpen] = useState(false);
    const [typed, setTyped] = useState("");
    return (
      <>
        <button onClick={() => setOpen(true)}>Ouvrir</button>
        {open && (
          <div role="dialog" aria-label="Fenêtre">
            <input aria-label="Mot de passe" value={typed} onChange={(e) => setTyped(e.target.value)} />
          </div>
        )}
      </>
    );
  }

  it("la fenêtre et la saisie de B n'existent plus sur A (organisations en cache)", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => ({ data: url.includes(A.id) ? A : B }));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(organizationKeys.internal(A.id), A);
    client.setQueryData(organizationKeys.internal(B.id), B);
    render(
      <MemoryRouter initialEntries={[`/organizations/${B.id}/team`]}>
        <QueryClientProvider client={client}>
          <Link to={`/organizations/${A.id}/team`}>vers A</Link>
          <Link to={`/organizations/${B.id}/team`}>vers B</Link>
          <Routes>
            <Route path="/organizations/:id/team" element={<OrganizationPage section="team">{() => <Section />}</OrganizationPage>} />
          </Routes>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("Ouvrir"));
    fireEvent.change(screen.getByLabelText("Mot de passe"), { target: { value: "secret" } });
    // A est en cache : aucun écran de chargement entre les deux
    fireEvent.click(screen.getByText("vers A"));
    await waitFor(() => expect(screen.getByText("Ouvrir")).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // Retour sur B (en cache, rendu immédiat) : rien de la saisie précédente
    fireEvent.click(screen.getByText("vers B"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue("secret")).not.toBeInTheDocument();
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

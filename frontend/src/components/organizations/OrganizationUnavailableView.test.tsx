import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import fixture from "@/api/__fixtures__/organization-lifecycle.json";
import type { ClosureResponse, LifecycleStatus, OrganizationRole, UnavailableOrganization } from "@/api/types";
import { OrganizationUnavailableView } from "./OrganizationUnavailableView";

vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: { type: "USER", id: "u" }, leaveActive: vi.fn(), switchToPersonal: vi.fn() }) }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u", phone: "+243810000000" }, isAuthenticated: true }) }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const [closingFixture, archivedFixture, suspendedFixture] = fixture.contexts.unavailable as unknown as UnavailableOrganization[];
const NOT_SUSPENDED = { suspended: false, measures: [] };
const SUSPENDED = { suspended: true, measures: ["FULL_SUSPENSION" as const] };
const INTERNAL_PATH = (id: string) => `accounts/organizations/${id}/internal/`;

const make = (lifecycle: LifecycleStatus, suspended: boolean, role: OrganizationRole, base = suspendedFixture): UnavailableOrganization => {
  const capabilities = role === "OWNER" ? ["org.archive", "org.leave", "org.view_internal", "org.view_restrictions"] : role === "ADMIN" ? ["org.leave", "org.view_internal", "org.view_restrictions"] : ["org.leave"];
  return { ...base, role, lifecycle_status: lifecycle, restrictions: suspended ? SUSPENDED : NOT_SUSPENDED, capabilities, lifecycle_origin: role === "OWNER" || role === "ADMIN" ? "MEMBERS" : null };
};

const renderView = (org: UnavailableOrganization, state?: { closure?: ClosureResponse }) =>
  render(
    <MemoryRouter initialEntries={[{ pathname: `/organizations/${org.id}`, state }]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <OrganizationUnavailableView org={org} />
      </QueryClientProvider>
    </MemoryRouter>,
  );

const CASES: { name: string; lifecycle: LifecycleStatus; suspended: boolean; badges: string[]; titles: string[] }[] = [
  { name: "suspendue", lifecycle: "ACTIVE", suspended: true, badges: ["Suspendue"], titles: [fr.org.unavailable.title.SUSPENDED] },
  { name: "fermeture en cours", lifecycle: "CLOSING", suspended: false, badges: ["Fermeture en cours"], titles: [fr.org.unavailable.title.CLOSING] },
  { name: "fermeture en cours + suspendue", lifecycle: "CLOSING", suspended: true, badges: ["Fermeture en cours", "Suspendue"], titles: [fr.org.unavailable.title.CLOSING, fr.org.unavailable.title.SUSPENDED] },
  { name: "archivée", lifecycle: "ARCHIVED", suspended: false, badges: ["Archivée"], titles: [fr.org.unavailable.title.ARCHIVED] },
  { name: "archivée + suspendue", lifecycle: "ARCHIVED", suspended: true, badges: ["Archivée", "Suspendue"], titles: [fr.org.unavailable.title.ARCHIVED, fr.org.unavailable.title.SUSPENDED] },
];

beforeEach(() => {
  online.value = true;
  vi.spyOn(apiClient, "get").mockResolvedValue({ data: {} });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("OrganizationUnavailableView : 5 cas d'états × rôles (spec L1-17 §4.1)", () => {
  for (const testCase of CASES) {
    for (const role of ["OWNER", "ADMIN", "EDITOR"] as const) {
      it(`${testCase.name} / ${role} : un bloc par axe dans l'ordre, badges, lien de détail selon la capacité`, () => {
        const org = make(testCase.lifecycle, testCase.suspended, role);
        renderView(org);
        const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
        expect(headings.slice(0, testCase.titles.length)).toEqual(testCase.titles);
        for (const badge of testCase.badges) expect(screen.getByLabelText(`Statut de l'organisation : ${badge}`)).toBeInTheDocument();
        expect(screen.getAllByRole("img", { name: /Statut de l'organisation/ })).toHaveLength(testCase.badges.length);

        const detail = screen.queryByRole("link", { name: fr.org.unavailable.seeDetail });
        if (testCase.suspended && role !== "EDITOR") expect(detail).toHaveAttribute("href", `/organizations/${org.id}/restrictions`);
        else expect(detail).not.toBeInTheDocument();
        if (testCase.suspended && role === "EDITOR") expect(screen.getByText(fr.org.unavailable.recourse.SUSPENDED.other)).toBeInTheDocument();

        // Aucune région vivante dans les blocs d'état, aucune donnée sensible
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
        expect(screen.queryByText("Agir sous ce profil")).not.toBeInTheDocument();
        expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
        expect(document.body.textContent).not.toMatch(/motif|NIF|sanction|note interne/i);
      });
    }
  }

  it("suspendue sans org.archive : « Quitter » seule action ; sans org.leave : aucun bouton", () => {
    renderView(make("ACTIVE", true, "EDITOR"));
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Quitter l'organisation" })).toBeEnabled();
    renderView({ ...make("ACTIVE", true, "EDITOR"), capabilities: [] });
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  it("le titre du document porte le nom et le premier état", () => {
    renderView(make("CLOSING", true, "OWNER"));
    expect(document.title).toBe(`${suspendedFixture.name} · Fermeture en cours`);
  });

  it("organisation convertie : phrase sur l'ancien compte entreprise (bloc de suspension)", () => {
    renderView({ ...make("ACTIVE", true, "OWNER"), migrated_from_business: true });
    expect(screen.getByText(fr.org.unavailable.migrated)).toBeInTheDocument();
  });

  it("hors ligne : « Quitter » désactivé avec la raison", () => {
    online.value = false;
    renderView(make("ACTIVE", true, "EDITOR"));
    expect(screen.getByRole("button", { name: "Quitter l'organisation" })).toBeDisabled();
    expect(screen.getByText(fr.common.offlineAction)).toBeInTheDocument();
  });
});

describe("fermeture en cours : date d'effet, obligations, annulation (§4.4, §7.6)", () => {
  it("date lue dans l'état de navigation : aucun appel à internal/, obligations listées sans donnée personnelle, codes inconnus génériques", () => {
    // Horloge figée avant la date d'effet du jeu de données : une date passée affiche un autre texte (test suivant)
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-13T12:00:00Z") });
    const org = { ...closingFixture };
    renderView(org, { closure: { ...(fixture.closure_closing as ClosureResponse), organization_id: org.id } });
    expect(screen.getByText(/Elle prendra effet au plus tôt le 20 décembre 2026/)).toBeInTheDocument();
    expect(screen.getByText(fr.org.closure.obligationsIntro)).toBeInTheDocument();
    expect(screen.getByText(fr.org.closure.obligation.payments_open)).toBeInTheDocument();
    expect(screen.getByText(fr.org.closure.obligation.other)).toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalled();
    // Annulation proposée (org.archive), action principale en bouton plein
    expect(screen.getByRole("button", { name: fr.org.closure.cancelTitle })).toBeInTheDocument();
  });

  it("sans état de navigation : une lecture de internal/ donne la date ; date passée = texte d'attente", async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ data: { lifecycle: { status: "CLOSING", closure_effective_at: "2020-01-01T00:00:00Z" } } });
    renderView(closingFixture);
    expect(await screen.findByText(fr.org.unavailable.effectivePending)).toBeInTheDocument();
    expect(apiClient.get).toHaveBeenCalledWith(INTERNAL_PATH(closingFixture.id));
  });

  it("lecture de internal/ en échec : aucun message d'erreur, le corps s'affiche sans date", async () => {
    vi.mocked(apiClient.get).mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_SECURITY" } } });
    renderView(closingFixture);
    expect(await screen.findByText(fr.org.unavailable.body.CLOSING)).toBeInTheDocument();
    expect(screen.queryByText(/prendra effet/)).not.toBeInTheDocument();
  });

  it("fermeture + suspension : pas d'appel à internal/ (refusé), texte sans date ; « Annuler la fermeture » reste l'action principale", () => {
    renderView(make("CLOSING", true, "OWNER", closingFixture));
    expect(apiClient.get).not.toHaveBeenCalled();
    expect(screen.getByText(fr.org.unavailable.closingNoDate)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: fr.org.closure.cancelTitle })).toBeInTheDocument();
    // Le bouton du bloc de suspension passe en contour : « Annuler la fermeture » est l'unique bouton plein
    expect(screen.getByRole("link", { name: fr.org.unavailable.seeDetail }).className).toMatch(/border/);
  });

  it("rôle sans org.archive : pas d'annulation", () => {
    renderView(make("CLOSING", false, "ADMIN", closingFixture));
    expect(screen.queryByRole("button", { name: fr.org.closure.cancelTitle })).not.toBeInTheDocument();
  });
});

describe("organisation archivée (§4.5)", () => {
  it("décision de Connecte+ : texte dédié ; origine absente (autres rôles) : pas de mention", () => {
    renderView({ ...archivedFixture, lifecycle_origin: "CONNECTE_PLUS", role: "ADMIN" });
    expect(screen.getByText(fr.org.unavailable.archivedByConnecte)).toBeInTheDocument();
    renderView({ ...archivedFixture, lifecycle_origin: null, role: "EDITOR", restrictions: NOT_SUSPENDED });
    expect(screen.getAllByText(fr.org.unavailable.archivedByConnecte)).toHaveLength(1);
  });

  it("restauration par l'aide, sans lien en V1 : aucun bouton de restauration, aucun « contactez »", () => {
    const { container } = renderView({ ...archivedFixture, role: "OWNER", restrictions: NOT_SUSPENDED, capabilities: ["org.leave"] });
    expect(screen.getByText(fr.org.unavailable.restoration.noLink)).toBeInTheDocument();
    expect(screen.queryByText(fr.org.unavailable.restoration.link)).not.toBeInTheDocument();
    expect(within(container).queryByText(/contactez/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /restaur/i })).not.toBeInTheDocument();
  });

  it("rôle sans responsabilité d'administration : texte « adressez-vous à un administrateur principal »", () => {
    renderView({ ...archivedFixture, role: "EDITOR", restrictions: NOT_SUSPENDED });
    expect(screen.getByText(fr.org.unavailable.recourse.ARCHIVED.other)).toBeInTheDocument();
  });
});

describe("source du fichier", () => {
  it("le champ `status` déprécié n'est lu nulle part dans la vue (recherche statique)", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    for (const file of ["components/organizations/OrganizationUnavailableView.tsx", "components/organizations/OrganizationStatusBadge.tsx", "lib/organization-state.ts"]) {
      const source = readFileSync(resolve(process.cwd(), "src", file), "utf-8");
      expect(source, file).not.toMatch(/\b(org|source)\.status\b(?![.\w])/);
    }
  });
});

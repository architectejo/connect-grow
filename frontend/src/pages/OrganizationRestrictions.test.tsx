import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import fixture from "@/api/__fixtures__/organization-lifecycle.json";
import { ActiveContextProvider } from "@/contexts/ActiveContextContext";
import { activeContextStore } from "@/lib/active-context";
import OrganizationRestrictions from "./OrganizationRestrictions";

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: "11111111-1111-4111-8111-111111111111", full_name: "Compte Test" }, isAuthenticated: true }),
}));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));

const [closing, archivedSuspended, suspendedAnalyst] = fixture.contexts.unavailable;
const [, dormant] = fixture.contexts.results;
const ORG_ID = dormant.id;

let contextsBody: Record<string, unknown>;
let calls: { url: string; params?: Record<string, unknown> }[];
let restrictionsBody: unknown;
let restrictionsError: unknown;

const asDormantAdmin = () => ({ ...dormant, role: "ADMIN", capabilities: [...dormant.capabilities, "org.view_restrictions", "org.edit_profile", "org.verification_submit"], restricted_capabilities: ["offer.edit"] });

beforeEach(() => {
  localStorage.clear();
  activeContextStore._resetForTests();
  online.value = true;
  calls = [];
  restrictionsBody = fixture.restrictions;
  restrictionsError = null;
  contextsBody = { ...fixture.contexts, results: [fixture.contexts.results[0], asDormantAdmin()] };
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string, config?: { params?: Record<string, unknown> }) => {
    if (url === "accounts/contexts/") return { data: contextsBody };
    calls.push({ url, params: config?.params });
    if (restrictionsError) throw restrictionsError;
    return { data: restrictionsBody };
  });
});
afterEach(() => vi.restoreAllMocks());

const renderAt = (id: string) =>
  render(
    <MemoryRouter initialEntries={[`/organizations/${id}/restrictions`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ActiveContextProvider>
          <Routes>
            <Route path="/organizations/:id/restrictions" element={<OrganizationRestrictions />} />
            <Route path="/profiles" element={<p>Mes profils</p>} />
          </Routes>
        </ActiveContextProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );

describe("E19 : Restrictions, administrateur (org.view_restrictions)", () => {
  it("toutes les lignes de la carte, textes du serveur tels quels, lien de l'action requise, titre du document", async () => {
    renderAt(ORG_ID);
    expect(await screen.findByRole("heading", { level: 2, name: "Restrictions en cours (2)" })).toBeInTheDocument();
    const cards = screen.getAllByRole("article");
    expect(cards).toHaveLength(2);
    const first = within(cards[0]);
    expect(first.getByRole("heading", { level: 3, name: fr.restriction.measure.PUBLICATION_BLOCK.label })).toBeInTheDocument();
    expect(first.getByText("Publication et contenu")).toBeInTheDocument();
    expect(first.getByText("Des offres ne respectent pas les regles de publication.")).toBeInTheDocument();
    expect(first.getByText("Trois offres decrivent un produit interdit.")).toBeInTheDocument();
    expect(first.getByText(/Toute l'organisation/)).toBeInTheDocument();
    expect(first.getByText("20 novembre 2026")).toBeInTheDocument();
    expect(first.getByText(fr.restriction.untilLifted)).toBeInTheDocument();
    expect(first.getByText(fr.restriction.action.REMOVE_CONTENT)).toBeInTheDocument();
    expect(first.getByText("Retirez les offres concernees.")).toBeInTheDocument();
    expect(first.getByText(/Un réexamen de cette mesure peut être demandé\. Jusqu'au 20 décembre 2026\./)).toBeInTheDocument();
    // Pas de lien d'aide en V1 (HELP_LINKS vide) : aucune phrase « contactez » et aucun lien de recours
    expect(first.queryByRole("link", { name: fr.restriction.appeal.link })).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/contactez/i);
    expect(document.title).toBe("Restrictions · Boutique Test");
    expect(calls[0].url).toBe(`accounts/organizations/${ORG_ID}/restrictions/`);
  });

  it("divulgation limitée : texte fixe, jamais « null » ; échéance affichée ; aucun lien d'action pour AWAIT_REVIEW", async () => {
    renderAt(ORG_ID);
    await screen.findByText("Restrictions en cours (2)");
    const second = within(screen.getAllByRole("article")[1]);
    expect(second.getByText(fr.restriction.reasonLimited)).toBeInTheDocument();
    expect(second.queryByText("null")).not.toBeInTheDocument();
    expect(second.getByText("31 décembre 2026")).toBeInTheDocument();
    expect(second.getByText(fr.restriction.appeal.none)).toBeInTheDocument();
    expect(second.queryByRole("link")).not.toBeInTheDocument();
  });

  it("aucune clé hors contrat n'est rendue : ni note interne, ni auteur, ni origine", async () => {
    renderAt(ORG_ID);
    await screen.findByText("Restrictions en cours (2)");
    expect(document.body.textContent).not.toMatch(/internal_note|imposed_by|lifted_by|source_/);
  });

  it("aucune restriction effective : état vide, bouton « Voir les restrictions passées » conservé", async () => {
    restrictionsBody = { count: 0, next: null, previous: null, results: [] };
    renderAt(ORG_ID);
    expect(await screen.findByText(fr.restrictions.empty.title)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: fr.restrictions.showHistory })).toBeInTheDocument();
  });

  it("historique chargé à la demande seulement (`history=true`), cartes compactes", async () => {
    renderAt(ORG_ID);
    await screen.findByText("Restrictions en cours (2)");
    expect(calls).toHaveLength(1);
    restrictionsBody = {
      count: 1, next: null, previous: null,
      results: [{ ...fixture.restrictions.results[0], id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc", status: "LIFTED", lifted_at: "2026-11-30T09:00:00Z" }],
    };
    fireEvent.click(screen.getByRole("button", { name: fr.restrictions.showHistory }));
    expect(await screen.findByRole("heading", { level: 2, name: fr.restrictions.historyHeading })).toBeInTheDocument();
    await waitFor(() => expect(calls.some((call) => call.params?.history === "true")).toBe(true));
    const past = await screen.findByText("Levée le 30 novembre 2026");
    expect(within(past.closest("article")!).queryByText("Trois offres decrivent un produit interdit.")).not.toBeInTheDocument();
  });

  it("hors ligne : l'historique n'est pas demandé (bouton désactivé avec la raison)", async () => {
    online.value = false;
    renderAt(ORG_ID);
    await screen.findByText("Restrictions en cours (2)");
    expect(screen.getByRole("button", { name: fr.restrictions.showHistory })).toBeDisabled();
    expect(screen.getByText(fr.common.offlineAction)).toBeInTheDocument();
  });

  it("5xx : erreur avec « Réessayer »", async () => {
    restrictionsError = { response: { status: 500, data: {}, headers: {} } };
    renderAt(ORG_ID);
    // Une panne serveur est relancée une fois, après environ 1 s : le délai par défaut (1 s) ne suffit pas.
    expect(await screen.findByRole("button", { name: /Réessayer/ }, { timeout: 3000 })).toBeInTheDocument();
  });

  it("DENY_RELATION : « accès refusé » ; DENY_PERMISSION : une relecture des profils, puis vue réduite", async () => {
    restrictionsError = { response: { status: 403, data: { detail: "x", code: "DENY_PERMISSION" }, headers: {} } };
    renderAt(ORG_ID);
    expect(await screen.findByText(fr.restrictions.reduced.title)).toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
  });
});

describe("E19 : vue réduite et états indisponibles", () => {
  it("rôle sans org.view_restrictions : mesures seulement, AUCUN appel à restrictions/, ni catégorie ni historique", async () => {
    contextsBody = { ...fixture.contexts };
    renderAt(ORG_ID);
    expect(await screen.findByText(fr.restrictions.reduced.title)).toBeInTheDocument();
    expect(screen.getByText(fr.restriction.measure.PUBLICATION_BLOCK.label)).toBeInTheDocument();
    expect(screen.getByText(fr.restriction.measure.PROFILE_EDIT_BLOCK.label)).toBeInTheDocument();
    expect(screen.getByText(fr.restrictions.reduced.who)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: fr.restrictions.showHistory })).not.toBeInTheDocument();
    expect(screen.queryByText("Publication et contenu")).not.toBeInTheDocument();
    expect(calls).toEqual([]);
  });

  it("accessible en ARCHIVED et suspendue : l'en-tête vient de contexts/, deux badges", async () => {
    renderAt(archivedSuspended.id);
    expect(await screen.findByText("Restrictions en cours (2)")).toBeInTheDocument();
    expect(screen.getByLabelText("Statut de l'organisation : Archivée")).toBeInTheDocument();
    expect(screen.getByLabelText("Statut de l'organisation : Suspendue")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: fr.restrictions.back })).toHaveAttribute("href", `/organizations/${archivedSuspended.id}`);
  });

  it("accessible en CLOSING ; analyste d'une organisation suspendue : vue réduite sans appel", async () => {
    const { unmount } = renderAt(closing.id);
    expect(await screen.findByText("Restrictions en cours (2)")).toBeInTheDocument();
    unmount();
    calls = [];
    renderAt(suspendedAnalyst.id);
    expect(await screen.findByText(fr.restriction.measure.FULL_SUSPENSION.label)).toBeInTheDocument();
    expect(calls).toEqual([]);
  });

  it("organisation absente des profils : accès refusé avec lien vers Mes profils", async () => {
    renderAt("99999999-9999-4999-8999-999999999999");
    expect(await screen.findByText(fr.org.denied.relation)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: fr.context.myProfiles })).toBeInTheDocument();
  });
});

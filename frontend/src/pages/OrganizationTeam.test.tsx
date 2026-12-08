import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { OrganizationInternal } from "@/api/types";
import identity from "@/api/__fixtures__/backend-identity.json";
import OrganizationTeam from "./OrganizationTeam";
import { OrganizationAnnouncerProvider } from "@/components/organizations/organization-announcer";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
const current = vi.hoisted(() => ({ org: null as unknown }));
vi.mock("@/components/organizations/OrganizationPage", () => ({
  // La page réelle héberge la région d'annonce unique (spec L1-17 §13)
  OrganizationPage: ({ children }: { children: (org: unknown) => ReactNode }) => <OrganizationAnnouncerProvider>{children(current.org)}</OrganizationAnnouncerProvider>,
}));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ leaveActive: vi.fn(), switchToPersonal: vi.fn(), active: { type: "USER", id: "u" } }) }));

// Rendu jsdom + Radix + fenêtres chargées à la demande : 1 à 3 s par cas sur la machine de développement, davantage
// quand toute la suite tourne en parallèle. Délai explicite propre à ce fichier (ne dépend pas de vitest.config.ts).
vi.setConfig({ testTimeout: 20_000 });

beforeAll(async () => {
  configure({ asyncUtilTimeout: 5000 });
  // Le dialogue d'invitation est chargé à l'ouverture (React.lazy) : on réchauffe le module
  await Promise.all([
    import("@/components/team/InviteDialog"),
    import("@/components/team/ChangeRoleDialog"),
    import("@/components/team/NominatePrimaryAdminDialog"),
    import("@/components/team/RemoveMemberDialog"),
    import("@/components/team/RevokeInvitationDialog"),
  ]);
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
afterEach(() => vi.restoreAllMocks());

const owner = identity.organization_internal_owner as unknown as OrganizationInternal;
const analyst = identity.organization_internal_analyst as unknown as OrganizationInternal;

const renderPage = (org: OrganizationInternal) => {
  current.org = org;
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url.endsWith("/invitations/") || url.endsWith("/primary-admin-nominations/")) return { data: { count: 0, next: null, previous: null, results: [] } };
    if (url.endsWith("/limits/")) return { data: { invitation_ttl_days: 7 } };
    return {
    data: {
      count: 1,
      next: null,
      previous: null,
      results: [{ membership_id: "00000000-0000-4000-8000-000000000001", display_name: "Marie K.", role: org.my_role, joined_at: "2026-09-09T08:00:00Z", is_self: true, is_last_effective_owner: null }],
    },
    };
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <OrganizationTeam />
      </QueryClientProvider>
    </MemoryRouter>,
  );
};

describe("écran Équipe", () => {
  it("affiche la liste, mon rôle, la carte « Quitter l'organisation » et le tableau des rôles replié", async () => {
    renderPage(owner);
    expect(await screen.findByText("Marie K.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Équipe" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Votre rôle" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Quitter l'organisation" }).length).toBeGreaterThan(0);
    const rolesToggle = screen.getByRole("button", { name: "Que peut faire chaque rôle ?" });
    expect(rolesToggle).toHaveAttribute("aria-expanded", "false");
  });

  it("administrateur principal : bouton « Inviter une personne » et onglets Membres / Invitations", async () => {
    renderPage(owner);
    await screen.findByText("Marie K.");
    expect(screen.getByRole("button", { name: "Inviter une personne" })).toBeEnabled();
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Membres", "Invitations"]);
    expect(screen.getByRole("tab", { name: "Membres" })).toHaveAttribute("aria-selected", "true");
  });

  it("organisation en revue de création : « Inviter » désactivé avec explication (en-tête et état vide), dialogue jamais ouvert", async () => {
    renderPage({ ...owner, governance: { primary_admin_state: "OK", under_review: true } });
    await screen.findByText("Marie K.");
    const header = screen.getByRole("button", { name: "Inviter une personne" });
    expect(header).toBeDisabled();
    const hintId = header.getAttribute("aria-describedby") as string;
    const hint = document.getElementById(hintId) as HTMLElement;
    expect(hint).toHaveTextContent("Les invitations seront possibles une fois l'examen de l'organisation par l'équipe Connecte+ terminé.");
    expect(hint.textContent).not.toMatch(/\d/);
    fireEvent.click(header);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // État vide de l'onglet Invitations : même bouton désactivé, même explication
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Invitations" }), { button: 0 });
    fireEvent.click(screen.getByRole("tab", { name: "Invitations" }));
    await screen.findByText("Aucune invitation en attente.");
    const buttons = screen.getAllByRole("button", { name: "Inviter une personne" });
    expect(buttons).toHaveLength(2);
    for (const button of buttons) {
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("aria-describedby", hintId);
    }
  });

  it("organisation hors revue (ou serveur sans governance) : « Inviter » actif, aucune explication", async () => {
    renderPage({ ...owner, governance: { primary_admin_state: "OK", under_review: false } });
    await screen.findByText("Marie K.");
    const header = screen.getByRole("button", { name: "Inviter une personne" });
    expect(header).toBeEnabled();
    expect(header).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByText(/examen de l'organisation/)).not.toBeInTheDocument();
  });

  it("analyste : lecture seule, ni onglets ni bouton d'invitation", async () => {
    renderPage(analyst);
    await screen.findByText("Marie K.");
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Inviter une personne" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Invitations/)).not.toBeInTheDocument();
  });

  it("membre (MEMBER) : lecture seule, son rôle « Membre » décrit, tableau des cinq rôles avec Membre en dernier", async () => {
    renderPage({ ...analyst, my_role: "MEMBER", capabilities: ["org.leave", "org.view_internal"] });
    await screen.findByText("Marie K.");
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Inviter une personne" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Actions pour Marie K." })).not.toBeInTheDocument();
    const yourRole = screen.getByRole("heading", { name: "Votre rôle" }).closest("section") as HTMLElement;
    expect(within(yourRole).getByText("Membre")).toBeInTheDocument();
    expect(within(yourRole).getByText(/ne voit pas les statistiques/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Que peut faire chaque rôle ?" }));
    const items = await screen.findAllByRole("listitem");
    const roles = items.filter((item) => item.querySelector("p.text-sm")).map((item) => item.querySelector(".gap-1")?.textContent);
    expect(roles).toEqual(["Administrateur principal", "Administrateur", "Éditeur", "Analyste", "Membre"]);
    const mine = items.find((item) => item.getAttribute("aria-current") === "true") as HTMLElement;
    expect(within(mine).getByText("Membre")).toBeInTheDocument();
    // Aucun « propriétaire » visible
    expect(document.body.textContent).not.toMatch(/propriétaire/i);
  });

  it("la requête des invitations en attente part à l'ouverture de l'onglet ; les demandes à confirmer, avec la page", async () => {
    renderPage(owner);
    await screen.findByText("Marie K.");
    const calls = (status: string) =>
      vi.mocked(apiClient.get).mock.calls.filter((c) => String(c[0]).endsWith("/invitations/") && (c[1] as { params?: { status?: string } })?.params?.status === status);
    const urls = () => calls("PENDING").map((c) => String(c[0]));
    expect(urls().some((u) => u.endsWith("/invitations/"))).toBe(false);
    // Section « À traiter » (spec D2 §4.4) : demandes AWAITING_CONFIRMATION chargées avec la page (org.manage_members)
    await waitFor(() => expect(calls("AWAITING_CONFIRMATION")).toHaveLength(1));
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Invitations" }), { button: 0 });
    fireEvent.click(screen.getByRole("tab", { name: "Invitations" }));
    expect(await screen.findByText("Aucune invitation en attente.")).toBeInTheDocument();
    expect(urls().some((u) => u.endsWith("/invitations/"))).toBe(true);
  });

  it("créer un lien : fenêtre d'invitation, puis « Terminer » sélectionne l'onglet Invitations et le jeton disparaît", async () => {
    const TOKEN = "tok_ABC-123_secretsecretsecretsecretsecret00";
    renderPage(owner);
    vi.spyOn(apiClient, "post").mockResolvedValue({
      data: { invitation_id: "44444444-4444-4444-8444-444444444441", role: "EDITOR", status: "PENDING", label: "", created_at: "x", expires_at: "2026-11-16T08:00:00Z", link_token: TOKEN },
    });
    await screen.findByText("Marie K.");
    fireEvent.click(screen.getByRole("button", { name: "Inviter une personne" }));
    const dialog = await screen.findByRole("dialog", { name: "Inviter une personne" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Éditeur/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Créer le lien" }));
    expect(await screen.findByLabelText("Lien d'invitation")).toHaveValue(`${window.location.origin}/organization-invitation#token=${TOKEN}`);
    fireEvent.click(screen.getByRole("button", { name: "Terminer" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("tab", { name: "Invitations" })).toHaveAttribute("aria-selected", "true");
    expect(document.body.innerHTML).not.toContain(TOKEN);
    expect(JSON.stringify({ ...sessionStorage, ...localStorage })).not.toContain(TOKEN);
  });

  it("région d'annonce unique aria-live=polite, vide au départ ; analyste : membres et nominations (les siennes), aucune requête d'invitations", async () => {
    renderPage(analyst);
    await screen.findByText("Marie K.");
    const live = screen.getAllByRole("status");
    expect(live).toHaveLength(1);
    expect(live[0]).toHaveAttribute("aria-live", "polite");
    expect(within(live[0]).queryByText(/./)).not.toBeInTheDocument();
    const urls = vi.mocked(apiClient.get).mock.calls.map((c) => String(c[0]));
    expect(urls.every((u) => u.endsWith("/members/") || u.endsWith("/primary-admin-nominations/"))).toBe(true);
    // Nominations (spec D2 §4.4) : tous les rôles, `?status=open`, une seule requête partagée par la section et la liste
    const nominationCalls = vi.mocked(apiClient.get).mock.calls.filter((c) => String(c[0]).endsWith("/primary-admin-nominations/"));
    expect(nominationCalls).toHaveLength(1);
    expect(nominationCalls[0][1]).toEqual({ params: { status: "open" } });
    expect(urls.some((u) => u.endsWith("/invitations/"))).toBe(false);
    // Section « À traiter » vide : absente
    expect(screen.queryByRole("heading", { name: "À traiter" })).not.toBeInTheDocument();
  });

  it("tableau des rôles : note « Administrateur principal ne s'obtient jamais par invitation »", async () => {
    renderPage(owner);
    await screen.findByText("Marie K.");
    fireEvent.click(screen.getByRole("button", { name: "Que peut faire chaque rôle ?" }));
    expect(
      await screen.findByText("Le rôle Administrateur principal ne s'obtient jamais par invitation : un administrateur principal propose la personne, qui doit accepter."),
    ).toBeInTheDocument();
  });

  it("onglets : cibles de 44 px", async () => {
    renderPage(owner);
    await screen.findByText("Marie K.");
    for (const tab of screen.getAllByRole("tab")) expect(tab.className).toContain("min-h-11");
  });

  it("fenêtre ouverte depuis l'état vide de l'onglet Invitations : le focus revient à ce bouton à l'annulation", async () => {
    renderPage(owner);
    await screen.findByText("Marie K.");
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Invitations" }), { button: 0 });
    fireEvent.click(screen.getByRole("tab", { name: "Invitations" }));
    await screen.findByText("Aucune invitation en attente.");
    const panel = screen.getByRole("tabpanel");
    const emptyAction = within(panel).getByRole("button", { name: "Inviter une personne" });
    // Comme sous Safari, le clic ne donne pas le focus au bouton : le déclencheur doit être transmis explicitement
    expect(document.activeElement).not.toBe(emptyAction);
    fireEvent.click(emptyAction);
    const dialog = await screen.findByRole("dialog", { name: "Inviter une personne" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(emptyAction).toHaveFocus());
  });

  it("bouton d'en-tête cliqué sans prendre le focus : le focus lui revient à l'annulation", async () => {
    renderPage(owner);
    await screen.findByText("Marie K.");
    const header = screen.getByRole("button", { name: "Inviter une personne" });
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.click(header);
    const dialog = await screen.findByRole("dialog", { name: "Inviter une personne" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(header).toHaveFocus());
  });
});

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { toast } from "sonner";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { AwaitingConfirmationInvitation, OrganizationInternal, OrganizationMember, PrimaryAdminNomination } from "@/api/types";
import identity from "@/api/__fixtures__/backend-identity.json";
import OrganizationTeam from "@/pages/OrganizationTeam";

// Section « À traiter » : nominations d'un Administrateur principal (L1-01-F5, spec D2 §4.4, §4.6, §10 ; contrat §7.3)
import { OrganizationAnnouncerProvider } from "@/components/organizations/organization-announcer";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { phone: "+243810000000" } }) }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
const current = vi.hoisted(() => ({ org: null as unknown }));
vi.mock("@/components/organizations/OrganizationPage", () => ({
  // La page réelle héberge la région d'annonce unique (spec L1-17 §13)
  OrganizationPage: ({ children }: { children: (org: unknown) => ReactNode }) => <OrganizationAnnouncerProvider>{children(current.org)}</OrganizationAnnouncerProvider>,
}));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ leaveActive: vi.fn(), switchToPersonal: vi.fn(), active: { type: "USER", id: "u" } }) }));

vi.setConfig({ testTimeout: 20_000 });

beforeAll(async () => {
  configure({ asyncUtilTimeout: 5000 });
  await Promise.all([
    import("./NominationResponseDialog"),
    import("./CancelNominationDialog"),
    import("./NominatePrimaryAdminDialog"),
    import("./ChangeRoleDialog"),
    import("./RemoveMemberDialog"),
    import("./ConfirmAdminInvitationDialog"),
    import("./RejectAdminInvitationDialog"),
  ]);
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

const ORG_NAME = "Kin Services";
const owner = { ...(identity.organization_internal_owner as unknown as OrganizationInternal), name: ORG_NAME };
const analyst = { ...(identity.organization_internal_analyst as unknown as OrganizationInternal), name: ORG_NAME };
const ORG = owner.id;

const member = (n: number, name: string, role: OrganizationMember["role"], extra: Partial<OrganizationMember> = {}): OrganizationMember => ({
  membership_id: `00000000-0000-4000-8000-00000000000${n}`,
  display_name: name,
  role,
  joined_at: "2026-09-09T08:00:00Z",
  is_self: false,
  is_last_effective_owner: null,
  ...extra,
});
const nomination = (n: number, extra: Partial<PrimaryAdminNomination> = {}): PrimaryAdminNomination => ({
  nomination_id: `99999999-0000-4000-8000-00000000000${n}`,
  kind: "PROMOTE",
  status: "PENDING_ACCEPTANCE",
  target: { membership_id: `00000000-0000-4000-8000-00000000000${n}`, display_name: "Jean T." },
  initiated_by_display_name: "Luc D.",
  initiator_new_role: null,
  requires_review: false,
  created_at: "2026-11-27T08:00:00Z",
  expires_at: "2026-12-04T08:00:00Z",
  decided_at: null,
  is_target_me: false,
  is_mine: false,
  can_cancel: false,
  ...extra,
});
const paged = <T,>(results: T[]) => ({ data: { count: results.length, next: null, previous: null, results } });
const apiError = (status: number, code?: string, headers: Record<string, string> = {}) => ({
  response: { status, data: code ? { detail: "Message du serveur", code } : {}, headers },
});

/** État serveur simulé : chaque GET relit les listes courantes (les tests les modifient pour simuler l'effet d'une action). */
const server = {
  members: [] as OrganizationMember[],
  nominations: [] as PrimaryAdminNomination[],
  awaiting: [] as AwaitingConfirmationInvitation[],
  nominationsError: false,
};

const renderPage = (org: OrganizationInternal) => {
  current.org = org;
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url.endsWith("/primary-admin-nominations/")) {
      if (server.nominationsError) throw apiError(500);
      return paged(server.nominations);
    }
    if (url.endsWith("/invitations/")) return paged(server.awaiting);
    if (url.endsWith("/limits/")) return { data: { invitation_ttl_days: 7 } };
    return paged(server.members);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const tree = () => (
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <OrganizationTeam />
      </QueryClientProvider>
    </MemoryRouter>
  );
  const view = render(tree());
  /** Nouveau rendu de la page : relit l'état du réseau simulé. */
  const refresh = () => view.rerender(tree());
  return { ...view, client, refresh };
};

const nominationGets = () => vi.mocked(apiClient.get).mock.calls.filter((c) => String(c[0]).endsWith("/primary-admin-nominations/")).length;
const liveRegion = () => screen.getByRole("status");

beforeEach(() => {
  online.value = true;
  server.members = [member(1, "Marie K.", "ANALYST", { is_self: true }), member(5, "Luc D.", "OWNER")];
  server.nominations = [];
  server.awaiting = [];
  server.nominationsError = false;
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.info).mockClear();
});
afterEach(() => {
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

describe("nomination qui me vise (variante target)", () => {
  const mine = (extra: Partial<PrimaryAdminNomination> = {}) =>
    nomination(1, { is_target_me: true, target: { membership_id: "00000000-0000-4000-8000-000000000001", display_name: "Marie K." }, ...extra });

  it("carte : titre, proposant, organisation, responsabilités, échéance, Accepter / Refuser ; aucun identifiant affiché", async () => {
    server.nominations = [mine()];
    renderPage(analyst);
    const section = (await screen.findByRole("heading", { level: 2, name: "À traiter" })).closest("section") as HTMLElement;
    expect(within(section).getByRole("heading", { level: 3, name: "Une nomination vous concerne" })).toBeInTheDocument();
    expect(within(section).getByRole("heading", { level: 4, name: "Vous êtes proposé(e) comme administrateur principal" })).toBeInTheDocument();
    expect(within(section).getByText(`Luc D. vous propose comme administrateur principal de « ${ORG_NAME} ».`)).toBeInTheDocument();
    expect(within(section).getByText(/En acceptant, vous répondrez de l'organisation sur Connecte\+/)).toBeInTheDocument();
    expect(within(section).getByText(/^Échéance : /)).toBeInTheDocument();
    expect(within(section).getByText("Nouvel administrateur principal")).toBeInTheDocument();
    expect(within(section).getByText("En attente d'acceptation")).toBeInTheDocument();
    expect(within(section).getByRole("button", { name: "Accepter la nomination" })).toBeEnabled();
    expect(within(section).getByRole("button", { name: "Refuser" })).toBeEnabled();
    expect(within(section).queryByText(/l'équipe Connecte\+ vérifiera/)).not.toBeInTheDocument();
    expect(within(section).queryByText(/prendra le rôle/)).not.toBeInTheDocument();
    const html = document.body.innerHTML;
    expect(html).not.toContain(mine().nomination_id);
    expect(html).not.toContain(mine().target.membership_id);
    expect(document.body.textContent).not.toMatch(/assurance|renforcée|vérifiée/i);
    // Un analyste ne charge jamais les demandes d'accès à confirmer
    expect(vi.mocked(apiClient.get).mock.calls.some((c) => String(c[0]).endsWith("/invitations/"))).toBe(false);
  });

  it("remplacement et revue requise : « Luc D. prendra le rôle Éditeur. » et note de vérification", async () => {
    server.nominations = [mine({ kind: "TRANSFER", initiator_new_role: "EDITOR", requires_review: true })];
    renderPage(analyst);
    expect(await screen.findByText("Luc D. prendra le rôle Éditeur.")).toBeInTheDocument();
    expect(screen.getByText("Remplacement d'un administrateur principal")).toBeInTheDocument();
    expect(screen.getByText("Après votre acceptation, l'équipe Connecte+ vérifiera la nomination. Votre rôle ne changera qu'après sa décision. Tant qu'elle n'a pas décidé, vous pourrez retirer votre acceptation.")).toBeInTheDocument();
  });

  it("accepter, aboutie (COMPLETED) : alerte (focus « Pas maintenant »), POST {confirm: true} sans mot de passe, toast, annonce, focus sur le h1", async () => {
    server.nominations = [mine()];
    const post = vi.spyOn(apiClient, "post").mockImplementation(async () => {
      server.nominations = [];
      return { data: mine({ status: "COMPLETED" }) };
    });
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Accepter la nomination" }));
    const dialog = await screen.findByRole("alertdialog", { name: `Devenir administrateur principal de « ${ORG_NAME} » ?` });
    expect(within(dialog).queryByLabelText("Votre mot de passe")).not.toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Pas maintenant" })).toHaveFocus());
    fireEvent.click(within(dialog).getByRole("button", { name: "Accepter" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/${mine().nomination_id}/accept/`, { confirm: true }));
    const done = `Vous êtes maintenant administrateur principal de « ${ORG_NAME} ».`;
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(done));
    expect(liveRegion()).toHaveTextContent(done);
    await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "Équipe" })).toHaveFocus());
  });

  it("« Pas maintenant » ferme sans appel et rend le focus au bouton « Accepter la nomination »", async () => {
    server.nominations = [mine()];
    const post = vi.spyOn(apiClient, "post");
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Accepter la nomination" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Pas maintenant" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(post).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Accepter la nomination" })).toHaveFocus());
  });

  it("accepter, mise en revue (PENDING_REVIEW) : toast, carte « en cours de vérification » avec « Retirer mon acceptation », focus sur son titre", async () => {
    server.nominations = [mine({ requires_review: true })];
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      server.nominations = [mine({ requires_review: true, status: "PENDING_REVIEW" })];
      return { data: mine({ requires_review: true, status: "PENDING_REVIEW" }) };
    });
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Accepter la nomination" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Accepter" }));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Nomination acceptée. L'équipe Connecte+ va la vérifier."));
    const title = await screen.findByRole("heading", { level: 4, name: "Votre nomination est en cours de vérification" });
    await waitFor(() => expect(title).toHaveFocus());
    expect(screen.getByText("Vérification par Connecte+")).toBeInTheDocument();
    expect(screen.getByText(/Votre rôle actuel ne change pas avant sa décision/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accepter la nomination" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retirer mon acceptation" })).toBeEnabled();
  });

  it("retirer mon acceptation pendant la revue : alerte, POST decline/ sans corps, toast, section vide → focus sur la liste des membres", async () => {
    server.nominations = [mine({ status: "PENDING_REVIEW", requires_review: true })];
    const post = vi.spyOn(apiClient, "post").mockImplementation(async () => {
      server.nominations = [];
      return { status: 204, data: "" };
    });
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Retirer mon acceptation" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Retirer votre acceptation ?" });
    expect(
      within(dialog).getByText(
        "La nomination prendra fin et votre rôle actuel ne changera pas. Pour la reprendre, il faudra une nouvelle proposition. Luc D. et les administrateurs principaux seront informés.",
      ),
    ).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Garder mon acceptation" })).toHaveFocus());
    fireEvent.click(within(dialog).getByRole("button", { name: "Retirer mon acceptation" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/${mine().nomination_id}/decline/`));
    expect(post.mock.calls[0]).toHaveLength(1);
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Acceptation retirée. Votre rôle ne change pas."));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "À traiter" })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("heading", { name: "Membres de l'équipe" })).toHaveFocus());
  });

  it("refuser : alerte « Refuser cette nomination ? » (focus « Garder la proposition »), POST decline/, toast et annonce", async () => {
    server.nominations = [mine()];
    const post = vi.spyOn(apiClient, "post").mockImplementation(async () => {
      server.nominations = [];
      return { status: 204, data: "" };
    });
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Refuser" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Refuser cette nomination ?" });
    expect(within(dialog).getByText("Votre rôle actuel ne change pas. Luc D. et les administrateurs principaux seront informés.")).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Garder la proposition" })).toHaveFocus());
    fireEvent.click(within(dialog).getByRole("button", { name: "Refuser" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/${mine().nomination_id}/decline/`));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Nomination refusée."));
    expect(liveRegion()).toHaveTextContent("Nomination refusée.");
  });

  it.each([
    ["404 nomination_not_found", apiError(404, "nomination_not_found")],
    ["409 nomination_not_pending", apiError(409, "nomination_not_pending")],
  ])("accepter, %s : fermeture, « n'est plus en attente », liste rechargée", async (_label, error) => {
    server.nominations = [mine()];
    vi.spyOn(apiClient, "post").mockRejectedValue(error);
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Accepter la nomination" }));
    const before = nominationGets();
    server.nominations = [];
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Accepter" }));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith("Cette nomination n'est plus en attente : elle a déjà été décidée, annulée ou invalidée, ou son échéance est passée."));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(nominationGets()).toBeGreaterThan(before);
  });

  it.each([
    ["409 last_effective_owner", apiError(409, "last_effective_owner"), "La nomination ne peut pas aboutir pour le moment"],
    ["409 last_owner", apiError(409, "last_owner"), "Elle reste ouverte."],
    ["403 DENY_SECURITY", apiError(403, "DENY_SECURITY"), "temporairement impossible"],
    ["403 DENY_OBJECT_STATE", apiError(403, "DENY_OBJECT_STATE"), "n'est plus dans un état qui permet cette action"],
    ["400 confirmation_required (inatteignable)", apiError(400, "confirmation_required"), "Une erreur est survenue. Réessayez."],
    ["réseau coupé", { isAxiosError: true, message: "Network Error" }, "Rechargez la page pour savoir si votre réponse a été prise en compte."],
  ])("accepter, %s : message dans l'alerte, qui reste ouverte ; aucun succès affiché", async (_label, error, text) => {
    server.nominations = [mine()];
    vi.spyOn(apiClient, "post").mockRejectedValue(error);
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Accepter la nomination" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Accepter" }));
    expect(await within(dialog).findByText(new RegExp(text.replace(/[.()+?]/g, "\\$&")))).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("429 : message de patience, bouton désactivé, une seule requête", async () => {
    server.nominations = [mine()];
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(apiError(429, undefined, { "retry-after": "600" }));
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Refuser" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Refuser" }));
    expect(await within(dialog).findByText("Trop de tentatives. Réessayez dans quelques minutes.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Refuser" })).toBeDisabled();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("hors ligne : carte conservée, boutons désactivés avec la raison", async () => {
    server.nominations = [mine()];
    online.value = false;
    renderPage(analyst);
    const accept = await screen.findByRole("button", { name: "Accepter la nomination" });
    expect(accept).toBeDisabled();
    expect(screen.getByRole("button", { name: "Refuser" })).toBeDisabled();
    expect(document.getElementById(accept.getAttribute("aria-describedby") as string)).toHaveTextContent("Reconnectez-vous pour effectuer cette action.");
  });
});

describe("nominations en cours (variante manager)", () => {
  beforeEach(() => {
    server.members = [member(1, "Marie K.", "OWNER", { is_self: true }), member(2, "Jean T.", "EDITOR"), member(3, "Awa B.", "ANALYST"), member(5, "Luc D.", "OWNER")];
  });

  it("cartes : genre, état, cible, « Proposé(e) par vous » (is_mine) ou par un autre, attente, échéance ; annulation seulement si can_cancel", async () => {
    server.nominations = [
      nomination(2, { is_mine: true, can_cancel: true }),
      nomination(3, {
        target: { membership_id: "00000000-0000-4000-8000-000000000003", display_name: "Awa B." },
        kind: "TRANSFER",
        initiator_new_role: "ADMIN",
        status: "PENDING_REVIEW",
        can_cancel: false,
      }),
    ];
    renderPage(owner);
    const group = (await screen.findByRole("heading", { level: 3, name: "Nominations en cours" })).parentElement as HTMLElement;
    expect(screen.queryByRole("heading", { name: "Une nomination vous concerne" })).not.toBeInTheDocument();
    const cards = within(group).getAllByRole("listitem");
    expect(within(cards[0]).getByRole("heading", { level: 4, name: "Jean T." })).toBeInTheDocument();
    expect(within(cards[0]).getByText("Proposé(e) par vous")).toBeInTheDocument();
    expect(within(cards[0]).getByText("La réponse de Jean T. est attendue.")).toBeInTheDocument();
    expect(within(cards[0]).getByRole("button", { name: "Annuler la nomination de Jean T." })).toBeEnabled();
    expect(within(cards[1]).getByText("Proposé(e) par Luc D.")).toBeInTheDocument();
    expect(within(cards[1]).getByText("Luc D. prendra le rôle Administrateur.")).toBeInTheDocument();
    expect(within(cards[1]).getByText("Awa B. a accepté. L'équipe Connecte+ vérifie la nomination avant qu'elle prenne effet.")).toBeInTheDocument();
    expect(within(cards[1]).queryByRole("button")).not.toBeInTheDocument();
    // Badge sur les lignes de la liste des membres
    expect(await screen.findAllByText("Proposé(e) administrateur principal")).toHaveLength(2);
  });

  it("annuler : alerte (focus « Garder la nomination »), POST cancel/ sans corps, toast, annonce, carte retirée", async () => {
    server.nominations = [nomination(2, { is_mine: true, can_cancel: true })];
    const post = vi.spyOn(apiClient, "post").mockImplementation(async () => {
      server.nominations = [];
      return { status: 204, data: "" };
    });
    renderPage(owner);
    fireEvent.click(await screen.findByRole("button", { name: "Annuler la nomination de Jean T." }));
    const dialog = await screen.findByRole("alertdialog", { name: "Annuler la nomination de Jean T. ?" });
    expect(within(dialog).getByText("Aucun rôle ne change. Jean T. et les administrateurs principaux seront informés.")).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Garder la nomination" })).toHaveFocus());
    fireEvent.click(within(dialog).getByRole("button", { name: "Annuler la nomination" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/${nomination(2).nomination_id}/cancel/`));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Nomination annulée."));
    expect(liveRegion()).toHaveTextContent("Nomination annulée.");
    await waitFor(() => expect(screen.queryByText("Nominations en cours")).not.toBeInTheDocument());
    // Le badge disparaît et « Proposer » revient dans le menu de la ligne
    await waitFor(() => expect(screen.queryByText("Proposé(e) administrateur principal")).not.toBeInTheDocument());
  });

  it("annuler, 403 DENY_PERMISSION : fermeture, « Vous ne pouvez plus annuler cette nomination. », liste rechargée", async () => {
    server.nominations = [nomination(2, { can_cancel: true })];
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(403, "DENY_PERMISSION"));
    renderPage(owner);
    fireEvent.click(await screen.findByRole("button", { name: "Annuler la nomination de Jean T." }));
    const before = nominationGets();
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Annuler la nomination" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Vous ne pouvez plus annuler cette nomination."));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(nominationGets()).toBeGreaterThan(before));
  });

  it.each([
    ["409 nomination_not_pending", apiError(409, "nomination_not_pending"), "info"],
    ["réseau coupé", { isAxiosError: true, message: "Network Error" }, "form"],
  ])("annuler, %s", async (_label, error, kind) => {
    server.nominations = [nomination(2, { can_cancel: true })];
    vi.spyOn(apiClient, "post").mockRejectedValue(error);
    renderPage(owner);
    fireEvent.click(await screen.findByRole("button", { name: "Annuler la nomination de Jean T." }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Annuler la nomination" }));
    if (kind === "info") {
      await waitFor(() => expect(toast.info).toHaveBeenCalledWith("Cette nomination n'est plus en attente : elle a déjà été décidée, annulée ou invalidée, ou son échéance est passée."));
    } else {
      expect(await within(dialog).findByText("Connexion perdue. Réessayez quand vous êtes reconnecté.")).toBeInTheDocument();
    }
  });

  it("proposer depuis la liste : après l'envoi, la carte apparaît dans « À traiter », qui reçoit le focus", async () => {
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      server.nominations = [nomination(2, { is_mine: true, can_cancel: true })];
      return { status: 201, data: nomination(2, { is_mine: true, can_cancel: true }) };
    });
    renderPage(owner);
    await screen.findByText("Jean T.");
    expect(screen.queryByRole("heading", { name: "À traiter" })).not.toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("button", { name: "Actions pour Jean T." }), { key: "Enter" });
    fireEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Proposer comme administrateur principal" }));
    const dialog = await screen.findByRole("dialog", { name: "Proposer Jean T. comme administrateur principal" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Ajouter un administrateur principal/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Continuer" }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Je confirme cette proposition" }));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: "Mot-de-passe-42" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Envoyer la proposition" }));
    const heading = await screen.findByRole("heading", { level: 2, name: "À traiter" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(liveRegion()).toHaveTextContent("Proposition envoyée à Jean T. : aucun rôle ne change avant sa réponse.");
    expect(screen.getByText("La réponse de Jean T. est attendue.")).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("Mot-de-passe-42");
  });
});

describe("états de la section « À traiter »", () => {
  it("chargement : section absente (aucun squelette)", () => {
    current.org = analyst;
    vi.spyOn(apiClient, "get").mockReturnValue(new Promise(() => undefined));
    render(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient()}>
          <OrganizationTeam />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    expect(screen.queryByRole("heading", { name: "À traiter" })).not.toBeInTheDocument();
  });

  it("vide : section absente", async () => {
    renderPage(analyst);
    await screen.findByText("Luc D.");
    await waitFor(() => expect(nominationGets()).toBe(1));
    expect(screen.queryByRole("heading", { name: "À traiter" })).not.toBeInTheDocument();
  });

  it("erreur de chargement des nominations : ligne compacte « Impossible de vérifier… » + « Réessayer » qui recharge ; la liste des membres reste", async () => {
    server.nominationsError = true;
    renderPage(analyst);
    expect(await screen.findByText("Impossible de vérifier les demandes en attente.")).toBeInTheDocument();
    expect(screen.getByText("Luc D.")).toBeInTheDocument();
    server.nominationsError = false;
    server.nominations = [nomination(1, { is_target_me: true })];
    const retry = screen.getAllByRole("button", { name: "Réessayer" }).find((b) => b.closest("section")?.querySelector("h2")?.textContent === "À traiter") as HTMLElement;
    fireEvent.click(retry);
    expect(await screen.findByRole("button", { name: "Accepter la nomination" })).toBeInTheDocument();
    expect(screen.queryByText("Impossible de vérifier les demandes en attente.")).not.toBeInTheDocument();
  });

  it("une nomination close renvoyée par erreur (EXPIRED) n'est pas rendue : l'interface ne calcule pas l'échéance", async () => {
    server.nominations = [nomination(1, { is_target_me: true, status: "EXPIRED" })];
    renderPage(analyst);
    await screen.findByText("Luc D.");
    await waitFor(() => expect(nominationGets()).toBe(1));
    expect(screen.queryByRole("heading", { name: "À traiter" })).not.toBeInTheDocument();
  });
});

describe("fenêtre ouverte quand la section se vide (seule carte, erreur réseau, rechargement vide)", () => {
  const NETWORK = { isAxiosError: true, message: "Network Error" };
  const awaitingRequest: AwaitingConfirmationInvitation = {
    invitation_id: "77777777-0000-4000-8000-000000000001",
    role: "ADMIN",
    status: "AWAITING_CONFIRMATION",
    label: "",
    created_at: "2026-11-24T08:00:00Z",
    expires_at: "2026-12-01T08:00:00Z",
    created_by_display_name: "Marie K.",
    is_mine: true,
    scope: { type: "ORGANIZATION", id: null },
    accepted_at: "2026-11-25T13:05:00Z",
    confirmation_expires_at: "2026-12-28T13:05:00Z",
    accepted_by_display_name: "Rose N.",
    accepted_by_phone_hint: "••47",
    can_confirm: true,
    inviter_has_authority: true,
  };

  /** La fenêtre reste, avec son message ; sa fermeture rend le focus à la liste ; elle ne se rouvre pas quand une carte revient. */
  const checkSurvivesThenCloses = async (client: QueryClient, role: "dialog" | "alertdialog", keep: string, restore: () => void) => {
    await waitFor(() => expect(screen.queryByRole("heading", { name: "À traiter", hidden: true })).not.toBeInTheDocument());
    const dialog = screen.getByRole(role);
    fireEvent.click(within(dialog).getByRole("button", { name: keep }));
    await waitFor(() => expect(screen.queryByRole(role)).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("heading", { name: "Membres de l'équipe" })).toHaveFocus());
    restore();
    await client.invalidateQueries();
    expect(await screen.findByRole("heading", { name: "À traiter" })).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(screen.queryByRole(role)).not.toBeInTheDocument();
  };

  it("nomination : message conservé dans la fenêtre", async () => {
    const mine = nomination(1, { is_target_me: true });
    server.nominations = [mine];
    vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const { client } = renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Refuser" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Refuser" }));
    await within(dialog).findByText(/Rechargez la page/);
    server.nominations = [];
    await client.invalidateQueries();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Accepter la nomination", hidden: true })).not.toBeInTheDocument());
    expect(within(screen.getByRole("alertdialog")).getByText(/Rechargez la page/)).toBeInTheDocument();
    await checkSurvivesThenCloses(client, "alertdialog", "Garder la proposition", () => {
      server.nominations = [mine];
    });
  });

  it("rejet d'une demande d'accès : message conservé dans la fenêtre", async () => {
    server.members = [member(1, "Marie K.", "OWNER", { is_self: true })];
    server.awaiting = [awaitingRequest];
    vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const { client } = renderPage(owner);
    fireEvent.click(await screen.findByRole("button", { name: "Rejeter la demande de Rose N." }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Rejeter" }));
    await within(dialog).findByText(/Connexion perdue/);
    server.awaiting = [];
    await client.invalidateQueries();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Rejeter la demande de Rose N.", hidden: true })).not.toBeInTheDocument());
    expect(within(screen.getByRole("alertdialog")).getByText(/Connexion perdue/)).toBeInTheDocument();
    await checkSurvivesThenCloses(client, "alertdialog", "Garder la demande", () => {
      server.awaiting = [awaitingRequest];
    });
  });

  it("confirmation d'une demande d'accès : message conservé dans la fenêtre", async () => {
    server.members = [member(1, "Marie K.", "OWNER", { is_self: true })];
    server.awaiting = [awaitingRequest];
    vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const { client } = renderPage(owner);
    fireEvent.click(await screen.findByRole("button", { name: "Confirmer l'accès de Rose N." }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Code à 6 chiffres"), { target: { value: "482913" } });
    fireEvent.click(within(dialog).getByRole("checkbox"));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: "Mot-de-passe-42" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirmer l'accès" }));
    await within(dialog).findByText(/Connexion perdue/);
    server.awaiting = [];
    await client.invalidateQueries();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Confirmer l'accès de Rose N.", hidden: true })).not.toBeInTheDocument());
    expect(within(screen.getByRole("dialog")).getByText(/Connexion perdue/)).toBeInTheDocument();
    await checkSurvivesThenCloses(client, "dialog", "Annuler", () => {
      server.awaiting = [awaitingRequest];
    });
  });
});

describe("coupure réseau, hors ligne et retrait d'acceptation", () => {
  const NETWORK = { isAxiosError: true, message: "Network Error" };
  const mine = (extra: Partial<PrimaryAdminNomination> = {}) => nomination(1, { is_target_me: true, ...extra });

  it("« Accepter » coupé puis reconnexion : nominations et membres relus, aucune relance de l'acceptation", async () => {
    server.nominations = [mine()];
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Accepter la nomination" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Accepter" }));
    await within(dialog).findByText(/Rechargez la page/);
    const memberGets = () => vi.mocked(apiClient.get).mock.calls.filter((c) => String(c[0]).endsWith("/members/")).length;
    const before = { nominations: nominationGets(), members: memberGets() };
    // Le serveur avait bien pris la réponse en compte
    server.nominations = [];
    act(() => onlineManager.setOnline(false));
    act(() => onlineManager.setOnline(true));
    await waitFor(() => expect(nominationGets()).toBeGreaterThan(before.nominations));
    await waitFor(() => expect(memberGets()).toBeGreaterThan(before.members));
    expect(post).toHaveBeenCalledTimes(1);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("« Annuler la nomination » hors ligne : bouton désactivé avec la raison", async () => {
    online.value = false;
    server.members = [member(1, "Marie K.", "OWNER", { is_self: true })];
    server.nominations = [nomination(2, { can_cancel: true })];
    renderPage(owner);
    const button = await screen.findByRole("button", { name: "Annuler la nomination de Jean T." });
    expect(button).toBeDisabled();
    expect(document.getElementById(button.getAttribute("aria-describedby") as string)).toHaveTextContent("Reconnectez-vous pour effectuer cette action.");
  });

  it("coupure pendant l'alerte d'annulation : bouton désactivé, aucun appel", async () => {
    server.members = [member(1, "Marie K.", "OWNER", { is_self: true })];
    server.nominations = [nomination(2, { can_cancel: true })];
    const post = vi.spyOn(apiClient, "post");
    const { refresh } = renderPage(owner);
    fireEvent.click(await screen.findByRole("button", { name: "Annuler la nomination de Jean T." }));
    await screen.findByRole("alertdialog");
    online.value = false;
    refresh();
    const submit = within(screen.getByRole("alertdialog")).getByRole("button", { name: "Annuler la nomination" });
    expect(submit).toBeDisabled();
    expect(within(screen.getByRole("alertdialog")).getByText("Reconnectez-vous pour effectuer cette action.")).toBeInTheDocument();
    fireEvent.click(submit);
    expect(post).not.toHaveBeenCalled();
  });

  const openWithdraw = async () => {
    server.nominations = [mine({ status: "PENDING_REVIEW", requires_review: true })];
    renderPage(analyst);
    fireEvent.click(await screen.findByRole("button", { name: "Retirer mon acceptation" }));
    return screen.findByRole("alertdialog", { name: "Retirer votre acceptation ?" });
  };
  const submitWithdraw = (dialog: HTMLElement) => fireEvent.click(within(dialog).getByRole("button", { name: "Retirer mon acceptation" }));

  it.each([
    ["409 nomination_not_pending", apiError(409, "nomination_not_pending")],
    ["404 nomination_not_found", apiError(404, "nomination_not_found")],
  ])("retrait, %s : fermeture et « n'est plus en attente »", async (_label, error) => {
    vi.spyOn(apiClient, "post").mockRejectedValue(error);
    const dialog = await openWithdraw();
    server.nominations = [];
    submitWithdraw(dialog);
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith("Cette nomination n'est plus en attente : elle a déjà été décidée, annulée ou invalidée, ou son échéance est passée."));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(toast.success).not.toHaveBeenCalled();
  });

  it.each([
    ["403 DENY_SECURITY", apiError(403, "DENY_SECURITY"), "temporairement impossible"],
    ["403 DENY_OBJECT_STATE", apiError(403, "DENY_OBJECT_STATE"), "n'est plus dans un état qui permet cette action"],
    ["429", apiError(429, undefined, { "retry-after": "600" }), "Trop de tentatives"],
    ["réseau coupé", NETWORK, "Rechargez la page pour savoir si votre réponse a été prise en compte."],
  ])("retrait, %s : message dans l'alerte, qui reste ouverte", async (_label, error, text) => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(error);
    const dialog = await openWithdraw();
    submitWithdraw(dialog);
    expect(await within(dialog).findByText(new RegExp(text.replace(/[.()+?]/g, "\\$&")))).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(toast.success).not.toHaveBeenCalled();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("initiateur inconnu (compte disparu) : textes de repli, jamais « null »", async () => {
    server.members = [member(1, "Marie K.", "OWNER", { is_self: true })];
    server.nominations = [mine({ initiated_by_display_name: null, kind: "TRANSFER", initiator_new_role: "EDITOR" }), nomination(2, { initiated_by_display_name: null })];
    renderPage(owner);
    expect(await screen.findByText(`La personne à l'origine de la proposition vous propose comme administrateur principal de « ${ORG_NAME} ».`)).toBeInTheDocument();
    expect(screen.getByText("La personne à l'origine de la proposition prendra le rôle Éditeur.")).toBeInTheDocument();
    expect(screen.getByText("Proposé(e) par un administrateur principal")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/null/);
  });
});

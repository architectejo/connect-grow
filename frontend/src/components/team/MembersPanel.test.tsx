import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast } from "sonner";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { OrganizationMember, OrganizationRole, PrimaryAdminNomination } from "@/api/types";
import { MembersPanel } from "./MembersPanel";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

// Rendu jsdom + Radix + fenêtres chargées à la demande : 1 à 3 s par cas sur la machine de développement, davantage
// quand toute la suite tourne en parallèle. Délai explicite propre à ce fichier (ne dépend pas de vitest.config.ts).
vi.setConfig({ testTimeout: 20_000 });

beforeAll(async () => {
  // Les fenêtres sont chargées à l'ouverture (React.lazy) : on réchauffe les modules pour ne pas dépendre de la charge de la machine
  configure({ asyncUtilTimeout: 5000 });
  await Promise.all([import("./ChangeRoleDialog"), import("./NominatePrimaryAdminDialog"), import("./RemoveMemberDialog")]);
  // Radix (menu, radios) mesure ses éléments : jsdom n'a pas ResizeObserver
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

const ORG = "11111111-1111-4111-8111-111111111111";
const MANAGE = ["org.view_internal", "org.manage_members", "org.manage_roles"];
const READ = ["org.view_internal"];
const PASSWORD = "Mot-de-passe-secret-42";

const make = (n: number, name: string, role: OrganizationRole, extra: Partial<OrganizationMember> = {}): OrganizationMember => ({
  membership_id: `00000000-0000-4000-8000-00000000000${n}`,
  display_name: name,
  role,
  joined_at: "2026-09-09T08:00:00Z",
  is_self: false,
  is_last_effective_owner: false,
  ...extra,
});
const ME_OWNER = make(1, "Marie K.", "OWNER", { is_self: true });
const ADMIN = make(2, "Paul M.", "ADMIN");
const EDITOR = make(3, "Jean T.", "EDITOR");
const ANALYST = make(4, "Awa B.", "ANALYST");
const CO_OWNER = make(5, "Luc D.", "OWNER");
const TEAM = [ME_OWNER, CO_OWNER, ADMIN, EDITOR, ANALYST];
const page = (results: OrganizationMember[], next: string | null = null) => ({ data: { count: results.length, next, previous: null, results } });
const apiError = (status: number, code?: string, headers: Record<string, string> = {}, data: Record<string, unknown> = {}) => ({
  response: { status, data: code ? { detail: "Message du serveur", code } : data, headers },
});

const nominationOf = (target: OrganizationMember, extra: Partial<PrimaryAdminNomination> = {}): PrimaryAdminNomination => ({
  nomination_id: `99999999-0000-4000-8000-00000000000${target.membership_id.slice(-1)}`,
  kind: "PROMOTE",
  status: "PENDING_ACCEPTANCE",
  target: { membership_id: target.membership_id, display_name: target.display_name },
  initiated_by_display_name: "Marie K.",
  initiator_new_role: null,
  requires_review: false,
  created_at: "2026-11-27T08:00:00Z",
  expires_at: "2026-12-04T08:00:00Z",
  decided_at: null,
  is_target_me: false,
  is_mine: true,
  can_cancel: true,
  ...extra,
});

/** Réponses GET selon l'URL : nominations ouvertes (`primary-admin-nominations/`) ou membres. */
const mockGet = (members: OrganizationMember[], nominations: PrimaryAdminNomination[] = []) =>
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string) =>
    String(url).endsWith("/primary-admin-nominations/") ? { data: { count: nominations.length, next: null, previous: null, results: nominations } } : page(members),
  );

const renderPanel = (role: OrganizationRole, capabilities: string[], members: OrganizationMember[] = TEAM, nominations: PrimaryAdminNomination[] = []) => {
  mockGet(members, nominations);
  const onAnnounce = vi.fn();
  const onNominated = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const tree = () => (
    <QueryClientProvider client={client}>
      <MembersPanel org={{ id: ORG, my_role: role, capabilities }} onAnnounce={onAnnounce} onNominated={onNominated} />
    </QueryClientProvider>
  );
  const view = render(tree());
  /** Nouveau rendu de la liste : relit l'état du réseau simulé. */
  const refresh = () => view.rerender(tree());
  return { ...view, refresh, onAnnounce, onNominated, client };
};

const trigger = (name: string) => screen.queryByRole("button", { name: `Actions pour ${name}` });
const openMenu = async (name: string) => {
  fireEvent.keyDown(trigger(name) as HTMLElement, { key: "Enter" });
  return screen.findByRole("menu");
};
const pick = async (name: string, item: string | RegExp) => {
  const menu = await openMenu(name);
  fireEvent.click(within(menu).getByRole("menuitem", { name: item }));
};

beforeEach(() => {
  online.value = true;
  window.innerWidth = 1024;
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
  vi.mocked(toast.info).mockClear();
});
afterEach(() => vi.restoreAllMocks());

describe("liste des membres : affichage selon le rôle", () => {
  it("administrateur principal : tableau avec en-têtes, noms abrégés, (vous), rôles et ancienneté", async () => {
    renderPanel("OWNER", MANAGE);
    expect(await screen.findByText("Paul M.")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: /Membres de l'équipe/ })).toBeInTheDocument();
    for (const header of ["Membre", "Rôle", "Dans l'équipe depuis", "Actions"]) expect(screen.getByRole("columnheader", { name: header })).toBeInTheDocument();
    expect(screen.getByText("(vous)")).toBeInTheDocument();
    const adminRow = screen.getByText("Paul M.").closest("tr") as HTMLElement;
    expect(within(adminRow).getByText("Administrateur")).toBeInTheDocument();
    expect(within(adminRow).getByText("septembre 2026")).toBeInTheDocument();
  });

  it("mobile : cartes empilées avec « Dans l'équipe depuis … »", async () => {
    window.innerWidth = 500;
    renderPanel("OWNER", MANAGE);
    expect(await screen.findByText("Paul M.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(TEAM.length);
    expect(screen.getAllByText("Dans l'équipe depuis septembre 2026")).toHaveLength(TEAM.length);
  });

  it("n'affiche aucun téléphone, e-mail ni identifiant de compte ou d'appartenance (règle 10)", async () => {
    const { container } = renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    const text = container.ownerDocument.body.textContent ?? "";
    expect(text).not.toMatch(/@|\+243|\d{9}/);
    for (const member of TEAM) expect(text).not.toContain(member.membership_id);
    expect(container.ownerDocument.body.innerHTML).not.toContain(ADMIN.membership_id);
  });

  it("aucun lien avec un plan, un prix ou une vérification (règles 2 et 3)", async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    expect(document.body.textContent).not.toMatch(/plan|abonnement|prix|payant|vérifi|\$|USD/i);
  });

  it("éditeur et analyste : liste en lecture seule, aucun menu", async () => {
    for (const role of ["EDITOR", "ANALYST"] as const) {
      const { unmount } = renderPanel(role, READ, TEAM.map((m) => ({ ...m, is_last_effective_owner: null })));
      await screen.findByText("Paul M.");
      expect(screen.queryByRole("button", { name: /Actions pour/ })).not.toBeInTheDocument();
      unmount();
    }
  });

  it("administrateur : menu sur les non-administrateurs principaux, texte « Réservé aux administrateurs principaux » sur un administrateur principal", async () => {
    renderPanel("ADMIN", MANAGE, [CO_OWNER, { ...ADMIN, is_self: true }, EDITOR]);
    await screen.findByText("Jean T.");
    expect(trigger("Luc D.")).not.toBeInTheDocument();
    expect(screen.getByText("Réservé aux administrateurs principaux")).toBeInTheDocument();
    expect(trigger("Paul M.")).not.toBeInTheDocument(); // sa propre ligne
    const menu = await openMenu("Jean T.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle", "Retirer de l'équipe"]);
  });

  it("badge « Seul administrateur principal actif » seulement si is_last_effective_owner vaut true ; aide sur sa propre ligne", async () => {
    renderPanel("OWNER", MANAGE, [{ ...ME_OWNER, is_last_effective_owner: true }, ADMIN, { ...EDITOR, is_last_effective_owner: null }]);
    await screen.findByText("Paul M.");
    expect(screen.getAllByText("Seul administrateur principal actif")).toHaveLength(1);
    expect(screen.getByText(/elle n'aura plus d'administrateur principal disponible/)).toBeInTheDocument();
    const badge = screen.getByText("Seul administrateur principal actif").closest("div") as HTMLElement;
    expect(badge).toHaveAttribute("title", expect.stringContaining("ne peuvent pas agir actuellement"));
    expect(document.getElementById(badge.getAttribute("aria-describedby") as string)).toHaveTextContent("ne peuvent pas agir actuellement");
  });

  it("ne bloque jamais d'avance sur le dernier administrateur principal : « Changer le rôle » reste proposé sur l'autre administrateur principal", async () => {
    renderPanel("OWNER", MANAGE, [{ ...ME_OWNER, is_last_effective_owner: true }, { ...CO_OWNER, is_last_effective_owner: false }]);
    await screen.findByText("Luc D.");
    const menu = await openMenu("Luc D.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle"]);
  });
});

describe("rôle Membre (contrat L1-01 §7.1, spec D2 §2.1 et §4.3)", () => {
  const MEMBER = make(6, "Rose N.", "MEMBER", { scope: { type: "ORGANIZATION", id: null } });

  it("un membre voit l'équipe sans aucun menu ni indication de gestion, sur aucune ligne", async () => {
    renderPanel("MEMBER", ["org.leave", "org.view_internal"], [CO_OWNER, ADMIN, EDITOR, ANALYST, { ...MEMBER, is_self: true, is_last_effective_owner: null }]);
    await screen.findByText("Rose N.");
    for (const name of ["Luc D.", "Paul M.", "Jean T.", "Awa B.", "Rose N."]) expect(trigger(name)).not.toBeInTheDocument();
    expect(screen.queryByText("Réservé aux administrateurs principaux")).not.toBeInTheDocument();
    expect(screen.queryByText("Pour retirer cet administrateur principal, changez d'abord son rôle.")).not.toBeInTheDocument();
    // Le rôle s'affiche par un badge « Membre », l'ancienneté par « Dans l'équipe depuis » (pas de confusion)
    expect(screen.getAllByText("Membre").length).toBeGreaterThanOrEqual(2); // en-tête de colonne + badge
    expect(screen.getByRole("columnheader", { name: "Dans l'équipe depuis" })).toBeInTheDocument();
  });

  it("mobile : carte du membre avec badge « Membre » et « Dans l'équipe depuis »", async () => {
    window.innerWidth = 375;
    renderPanel("MEMBER", ["org.leave", "org.view_internal"], [{ ...MEMBER, is_self: true }]);
    await screen.findByText("Rose N.");
    expect(screen.getByText("Membre")).toBeInTheDocument();
    expect(screen.getByText("Dans l'équipe depuis septembre 2026")).toBeInTheDocument();
  });

  it("un administrateur principal gère un membre : changer le rôle, proposer comme administrateur principal, retirer", async () => {
    renderPanel("OWNER", MANAGE, [ME_OWNER, MEMBER]);
    await screen.findByText("Rose N.");
    const menu = await openMenu("Rose N.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle", "Proposer comme administrateur principal", "Retirer de l'équipe"]);
  });

  it("changer le rôle : Membre proposé en dernier, périmètre affiché sous le titre, jamais envoyé", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { ...MEMBER, role: "ANALYST" } });
    renderPanel("ADMIN", MANAGE, [{ ...ADMIN, is_self: true }, MEMBER]);
    await screen.findByText("Rose N.");
    await pick("Rose N.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog", { name: "Changer le rôle de Rose N." });
    expect(within(dialog).getByText("Périmètre : Toute l'organisation")).toBeInTheDocument();
    const radios = within(dialog).getAllByRole("radio");
    expect(radios.map((radio) => radio.getAttribute("value"))).toEqual(["ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
    expect(within(dialog).getByRole("radio", { name: /^Membre/ })).toBeChecked();
    // Aucun contrôle de saisie du périmètre (spec D2 §2.4)
    expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Analyste/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith(`accounts/organizations/${ORG}/members/${MEMBER.membership_id}/`, { role: "ANALYST" }));
  });

  it("serveur antérieur sans `scope` : aucune ligne de périmètre, rien d'inventé", async () => {
    renderPanel("OWNER", MANAGE, [ME_OWNER, EDITOR]);
    await screen.findByText("Jean T.");
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText(/Périmètre/)).not.toBeInTheDocument();
  });
});

describe("menu d'actions d'un administrateur principal", () => {
  it("cible non administrateur principal : changer le rôle, proposer, puis retirer après un séparateur destructif ; aucun « transférer »", async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    expect(trigger("Marie K.")).not.toBeInTheDocument(); // pas de menu sur sa propre ligne
    const menu = await openMenu("Paul M.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle", "Proposer comme administrateur principal", "Retirer de l'équipe"]);
    expect(within(menu).getByRole("separator")).toBeInTheDocument();
    expect(within(menu).queryByText(/Transférer/)).not.toBeInTheDocument();
  });

  it("cible administrateur principal : ni « Retirer » ni « Proposer », avec l'indication « changez d'abord son rôle »", async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    const menu = await openMenu("Luc D.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle"]);
    expect(screen.getByText("Pour retirer cet administrateur principal, changez d'abord son rôle.")).toBeInTheDocument();
  });

  it("nomination ouverte : badge « Proposé(e) administrateur principal » (icône et texte) sur la ligne, « Proposer » masqué", async () => {
    renderPanel("OWNER", MANAGE, TEAM, [nominationOf(EDITOR)]);
    await screen.findByText("Jean T.");
    const row = screen.getByText("Jean T.").closest("tr") as HTMLElement;
    expect(await within(row).findByText("Proposé(e) administrateur principal")).toBeInTheDocument();
    expect(within(row).getByText("Proposé(e) administrateur principal").querySelector("svg")).not.toBeNull();
    expect(screen.getAllByText("Proposé(e) administrateur principal")).toHaveLength(1);
    const menu = await openMenu("Jean T.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle", "Retirer de l'équipe"]);
    // Les identifiants servent à la correspondance, jamais affichés
    expect(document.body.innerHTML).not.toContain(EDITOR.membership_id);
  });

  it("un administrateur voit le badge mais n'a jamais « Proposer »", async () => {
    renderPanel("ADMIN", MANAGE, [CO_OWNER, { ...ADMIN, is_self: true }, EDITOR, ANALYST], [nominationOf(EDITOR, { is_mine: false, can_cancel: false })]);
    expect(await screen.findByText("Proposé(e) administrateur principal")).toBeInTheDocument();
    const menu = await openMenu("Awa B.");
    expect(within(menu).getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Changer le rôle", "Retirer de l'équipe"]);
  });

  it("le déclencheur a un nom accessible propre à la ligne et le menu s'ouvre au clavier (Entrée)", async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    const button = screen.getByRole("button", { name: "Actions pour Paul M." });
    expect(button).toHaveAttribute("aria-haspopup", "menu");
    expect(await openMenu("Paul M.")).toBeInTheDocument();
  });
});

describe("changer le rôle (E6b)", () => {
  it("rôle simple : un seul écran, corps { role } sans mot de passe, toast et annonce, fenêtre fermée", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { ...EDITOR, role: "ANALYST" } });
    const { onAnnounce } = renderPanel("OWNER", MANAGE);
    await screen.findByText("Jean T.");
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog", { name: "Changer le rôle de Jean T." });
    const save = within(dialog).getByRole("button", { name: "Enregistrer le rôle" });
    expect(save).toBeDisabled(); // rôle inchangé
    expect(within(dialog).getByRole("radio", { name: /Éditeur/ })).toBeChecked();
    expect(within(dialog).getByText("(rôle actuel)")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Analyste/ }));
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(patch).toHaveBeenCalledWith(`accounts/organizations/${ORG}/members/${EDITOR.membership_id}/`, { role: "ANALYST" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(toast.success).toHaveBeenCalledWith("Le rôle de Jean T. est maintenant Analyste.");
    expect(onAnnounce).toHaveBeenCalledWith("Le rôle de Jean T. est maintenant Analyste.");
  });

  it("l'administrateur ne peut pas choisir Administrateur principal, et ne voit pas l'indication de nomination", async () => {
    renderPanel("ADMIN", MANAGE, [{ ...ADMIN, is_self: true }, EDITOR]);
    await screen.findByText("Jean T.");
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByRole("radio")).toHaveLength(4);
    expect(within(dialog).queryByRole("radio", { name: /^Administrateur principal/ })).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/Proposer comme administrateur principal/)).not.toBeInTheDocument();
  });

  it("l'administrateur principal non plus (spec D2 §5.1) : quatre rôles, indication « Proposer comme administrateur principal », un seul écran", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { ...ADMIN, role: "EDITOR" } });
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    await pick("Paul M.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByRole("radio").map((radio) => radio.getAttribute("value"))).toEqual(["ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
    expect(within(dialog).queryByRole("radio", { name: /^Administrateur principal/ })).not.toBeInTheDocument();
    expect(
      within(dialog).getByText("Pour faire de Paul M. un administrateur principal, utilisez « Proposer comme administrateur principal » dans le menu de sa ligne."),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Éditeur/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    // Promotion ou rôle simple : jamais de mot de passe, jamais OWNER
    await waitFor(() => expect(patch).toHaveBeenCalledWith(`accounts/organizations/${ORG}/members/${ADMIN.membership_id}/`, { role: "EDITOR" }));
    expect(JSON.stringify(patch.mock.calls)).not.toContain("OWNER");
  });

  it("400 use_primary_admin_nomination (inatteignable) : texte qui renvoie vers la nomination, fenêtre ouverte", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue(apiError(400, "use_primary_admin_nomination"));
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Jean T.");
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /Analyste/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    expect(await within(dialog).findByText("Pour nommer un administrateur principal, utilisez « Proposer comme administrateur principal ».")).toBeInTheDocument();
  });

  it("rétrogradation d'un autre administrateur principal : focus initial sur le premier rôle, texte de notification", async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    await pick("Luc D.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    // Son rôle actuel n'est pas proposé : aucun choix coché, focus sur le premier
    expect(within(dialog).getAllByRole("radio").every((radio) => radio.getAttribute("aria-checked") === "false")).toBe(true);
    await waitFor(() => expect(within(dialog).getByRole("radio", { name: /^Administrateur(?! principal)/ })).toHaveFocus());
    expect(within(dialog).queryByText(/Pour faire de Luc D\./)).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Membre/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    expect(
      within(dialog).getByText(
        "Luc D. ne sera plus administrateur principal. Cette personne perdra la gestion des administrateurs, l'archivage de l'organisation et la possibilité de proposer un administrateur principal. Elle et tous les administrateurs principaux en seront informés.",
      ),
    ).toBeInTheDocument();
  });

  it("rétrogradation d'un administrateur principal : étape 2 avec le texte de rétrogradation ; « Retour » revient au choix", async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    await pick("Luc D.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /^Administrateur(?! principal)/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    expect(within(dialog).getByText(/Luc D\. ne sera plus administrateur principal/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Retour" }));
    expect(within(dialog).getAllByRole("radio")).toHaveLength(4);
    expect(within(dialog).queryByLabelText("Votre mot de passe")).not.toBeInTheDocument();
  });

  it("rétrogradation réussie : PATCH {role, confirm: true, password} exact ; aucune trace du mot de passe (stockages, URL, DOM, caches)", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { ...CO_OWNER, role: "ADMIN" } });
    const { client } = renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    await pick("Luc D.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /^Administrateur(?! principal)/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    expect(patch).not.toHaveBeenCalled();
    const confirmButton = within(dialog).getByRole("button", { name: "Confirmer le changement" });
    expect(confirmButton).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Je confirme ce changement" }));
    expect(confirmButton).toBeDisabled(); // mot de passe encore vide
    const password = within(dialog).getByLabelText("Votre mot de passe");
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    fireEvent.change(password, { target: { value: PASSWORD } });
    fireEvent.click(confirmButton);
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0]).toEqual([`accounts/organizations/${ORG}/members/${CO_OWNER.membership_id}/`, { role: "ADMIN", confirm: true, password: PASSWORD }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(JSON.stringify({ ...localStorage })).not.toContain(PASSWORD);
    expect(JSON.stringify({ ...sessionStorage })).not.toContain(PASSWORD);
    expect(window.location.href).not.toContain(PASSWORD);
    expect(document.body.innerHTML).not.toContain(PASSWORD);
    expect(JSON.stringify(client.getQueryCache().getAll().map((q) => [q.queryKey, q.state.data]))).not.toContain(PASSWORD);
    await waitFor(() => expect(JSON.stringify(client.getMutationCache().getAll().map((m) => m.state.variables))).not.toContain(PASSWORD));
  });

  const strongChange = async (error: unknown) => {
    const patch = vi.spyOn(apiClient, "patch").mockRejectedValue(error);
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    await pick("Luc D.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /^Administrateur(?! principal)/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    fireEvent.click(within(dialog).getByRole("checkbox"));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirmer le changement" }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    return dialog;
  };

  it("403 reauthentication_failed : erreur sous le champ, mot de passe vidé, focus sur le champ, fenêtre ouverte", async () => {
    const dialog = await strongChange(apiError(403, "reauthentication_failed"));
    const password = await within(dialog).findByLabelText("Votre mot de passe");
    expect(await within(dialog).findByText("Mot de passe incorrect.")).toBeInTheDocument();
    expect(password).toHaveValue("");
    expect(password).toHaveAttribute("aria-invalid", "true");
    expect(password).toHaveAttribute("aria-describedby", expect.stringContaining("error"));
    await waitFor(() => expect(password).toHaveFocus());
    expect(within(dialog).getByRole("checkbox")).toBeChecked(); // valeurs conservées
  });

  it.each([
    ["409 last_owner", apiError(409, "last_owner"), "Une organisation doit toujours avoir au moins un administrateur principal."],
    ["409 last_effective_owner", apiError(409, "last_effective_owner"), "Cette organisation a des offres actives"],
    ["400 user_unavailable", apiError(400, "user_unavailable"), "Ce changement n'est pas possible pour ce compte pour le moment."],
    ["400 confirmation_required", apiError(400, "confirmation_required"), "Cochez la case de confirmation"],
    ["400 password_required", apiError(400, "password_required"), "Saisissez votre mot de passe pour continuer."],
    ["403 DENY_SECURITY", apiError(403, "DENY_SECURITY"), "temporairement impossible"],
    ["403 DENY_OBJECT_STATE", apiError(403, "DENY_OBJECT_STATE"), "n'est plus dans un état qui permet cette action"],
    ["réseau coupé", { isAxiosError: true, message: "Network Error" }, "Connexion perdue. Réessayez quand vous êtes reconnecté."],
  ])("%s : message dans la fenêtre, qui reste ouverte", async (_label, error, text) => {
    const dialog = await strongChange(error);
    expect(await within(dialog).findByText(new RegExp(text.replace(/[.()]/g, "\\$&")))).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("409 primary_admin_change_requires_verification (D7) : message, mot de passe vidé, bouton désactivé jusqu'à la fermeture", async () => {
    const dialog = await strongChange(apiError(409, "primary_admin_change_requires_verification"));
    expect(
      await within(dialog).findByText(
        "Dans cette organisation, le changement de rôle d'un administrateur principal doit être traité par l'équipe Connecte+. Aucun changement n'a été fait.",
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Votre mot de passe")).toHaveValue("");
    // Même avec un nouveau mot de passe, rien ne peut plus partir
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    expect(within(dialog).getByRole("button", { name: "Confirmer le changement" })).toBeDisabled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // Aucun niveau de vérification affiché (règle 3)
    expect(dialog.textContent).not.toMatch(/renforcée|vérifiée/i);
  });

  it("rétrogradation réussie d'un administrateur principal : nominations et demandes à confirmer rechargées", async () => {
    vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { ...CO_OWNER, role: "ADMIN" } });
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    const get = vi.mocked(apiClient.get);
    await pick("Luc D.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /^Administrateur(?! principal)/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    fireEvent.click(within(dialog).getByRole("checkbox"));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    const before = get.mock.calls.filter((c) => String(c[0]).endsWith("/primary-admin-nominations/")).length;
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirmer le changement" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(get.mock.calls.filter((c) => String(c[0]).endsWith("/primary-admin-nominations/")).length).toBeGreaterThan(before));
  });

  it("429 : message de patience, bouton désactivé", async () => {
    const dialog = await strongChange(apiError(429, undefined, { "retry-after": "600" }));
    expect(await within(dialog).findByText("Trop de tentatives. Réessayez dans quelques minutes.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Confirmer le changement" })).toBeDisabled();
  });

  it("403 DENY_PERMISSION : fenêtre fermée, texte « votre rôle ne permet pas », liste rechargée", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockRejectedValue(apiError(403, "DENY_PERMISSION"));
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Jean T.");
    const get = vi.mocked(apiClient.get);
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /Analyste/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    await waitFor(() => expect(patch).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("Votre rôle ne permet pas cette action"));
    await waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(1));
  });

  it("404 member_not_found : fenêtre fermée, information, liste rechargée", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue(apiError(404, "member_not_found"));
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Jean T.");
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /Analyste/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith("Cette personne ne fait plus partie de l'équipe."));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("400 {role: [...]} : message du serveur sous la liste des rôles", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue(apiError(400, undefined, {}, { role: ["Ce rôle n'est pas valide."] }));
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Jean T.");
    await pick("Jean T.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /Analyste/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    expect(await within(dialog).findByText("Ce rôle n'est pas valide.")).toBeInTheDocument();
  });
});

describe("proposer comme administrateur principal (E6f)", () => {
  const open = async (nominations: PrimaryAdminNomination[] = []) => {
    const view = renderPanel("OWNER", MANAGE, TEAM, nominations);
    await screen.findByText("Paul M.");
    await pick("Paul M.", "Proposer comme administrateur principal");
    const dialog = await screen.findByRole("dialog", { name: "Proposer Paul M. comme administrateur principal" });
    return { ...view, dialog };
  };
  const toStep2 = (dialog: HTMLElement, kind: RegExp = /Ajouter un administrateur principal/) => {
    fireEvent.click(within(dialog).getByRole("radio", { name: kind }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Continuer" }));
  };
  const fill = (dialog: HTMLElement) => {
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Je confirme cette proposition" }));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
  };
  const send = (dialog: HTMLElement) => fireEvent.click(within(dialog).getByRole("button", { name: "Envoyer la proposition" }));

  it("étape 1 : aucun genre présélectionné, « Continuer » désactivé, déroulé en quatre étapes, focus sur le premier choix", async () => {
    const { dialog } = await open();
    const kinds = within(dialog).getByRole("radiogroup", { name: "Que souhaitez-vous faire ?" });
    expect(within(kinds).getAllByRole("radio").every((radio) => radio.getAttribute("aria-checked") === "false")).toBe(true);
    expect(within(dialog).getByText("Paul M. devient administrateur principal. Vous le restez aussi.")).toBeInTheDocument();
    expect(within(dialog).getByText("Paul M. devient administrateur principal. Vous prenez le rôle choisi ci-dessous.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Continuer" })).toBeDisabled();
    expect(within(dialog).getByRole("heading", { name: "Comment ça se passe" })).toBeInTheDocument();
    expect(within(dialog).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Paul M. reçoit une notification et doit accepter.",
      "Tous les administrateurs principaux sont informés à chaque étape.",
      "Pour certaines organisations, l'équipe Connecte+ vérifie aussi la nomination avant qu'elle prenne effet.",
      "Sans réponse avant l'échéance, la proposition expire. Vous pouvez l'annuler tant qu'elle n'a pas abouti.",
    ]);
    await waitFor(() => expect(within(dialog).getByRole("radio", { name: /Ajouter un administrateur principal/ })).toHaveFocus());
    // Aucun mot de passe à l'étape 1 ; aucun plan ni prix (règle 2)
    expect(within(dialog).queryByLabelText("Votre mot de passe")).not.toBeInTheDocument();
    expect(dialog.textContent).not.toMatch(/plan|abonnement|prix|payant|\$|USD/i);
  });

  it("« Me remplacer » : rôle de repli Administrateur présélectionné, puis Éditeur, Analyste, Membre ; jamais Administrateur principal", async () => {
    const { dialog } = await open();
    expect(within(dialog).queryByRole("radiogroup", { name: "Votre rôle après le remplacement" })).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Me remplacer/ }));
    const roles = within(dialog).getByRole("radiogroup", { name: "Votre rôle après le remplacement" });
    expect(within(roles).getAllByRole("radio").map((radio) => radio.getAttribute("value"))).toEqual(["ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
    expect(within(roles).getByRole("radio", { name: /^Administrateur(?! principal)/ })).toBeChecked();
  });

  it("« Me remplacer » désactivé, avec la raison, si un remplacement est déjà en cours", async () => {
    const { dialog } = await open([nominationOf(EDITOR, { kind: "TRANSFER", initiator_new_role: "ADMIN" })]);
    const transfer = within(dialog).getByRole("radio", { name: /Me remplacer/ });
    expect(transfer).toBeDisabled();
    expect(document.getElementById(transfer.getAttribute("aria-describedby") as string)).toHaveTextContent("Un remplacement est déjà en cours dans l'organisation.");
    expect(within(dialog).getByRole("radio", { name: /Ajouter un administrateur principal/ })).toBeEnabled();
  });

  it("« Ajouter » : étape 2 (récapitulatif, case, mot de passe, identifiant caché), POST PROMOTE avec my_new_role null ; toast, annonce, focus « À traiter »", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: nominationOf(ADMIN) });
    const { dialog, onAnnounce, onNominated } = await open();
    toStep2(dialog);
    expect(within(dialog).getByText("Paul M. deviendra administrateur principal après son acceptation.")).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole("checkbox", { name: "Je confirme cette proposition" })).toHaveFocus());
    const submit = within(dialog).getByRole("button", { name: "Envoyer la proposition" });
    expect(submit).toBeDisabled();
    // Identifiant de connexion caché pour le gestionnaire de mots de passe (déjà en place)
    expect(dialog.querySelector('input[autocomplete="username"]')).not.toBeNull();
    const password = within(dialog).getByLabelText("Votre mot de passe");
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    fill(dialog);
    expect(submit).toBeEnabled();
    send(dialog);
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/`, {
        membership_id: ADMIN.membership_id,
        kind: "PROMOTE",
        my_new_role: null,
        confirm: true,
        password: PASSWORD,
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const sent = "Proposition envoyée à Paul M. : aucun rôle ne change avant sa réponse.";
    expect(toast.success).toHaveBeenCalledWith(sent);
    expect(onAnnounce).toHaveBeenCalledWith(sent);
    expect(onNominated).toHaveBeenCalledTimes(1);
    // Aucun appel à l'ancienne route
    expect(post.mock.calls.some(([url]) => String(url).includes("transfer-ownership"))).toBe(false);
  });

  it("« Me remplacer » avec Membre : récapitulatif « Vous prendrez alors le rôle Membre. », POST TRANSFER my_new_role MEMBER", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: nominationOf(ADMIN, { kind: "TRANSFER", initiator_new_role: "MEMBER" }) });
    const { dialog } = await open();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Me remplacer/ }));
    fireEvent.click(within(dialog).getByRole("radio", { name: /^Membre/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Continuer" }));
    expect(within(dialog).getByText(/Vous prendrez alors le rôle Membre\./)).toBeInTheDocument();
    fill(dialog);
    send(dialog);
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/`, {
        membership_id: ADMIN.membership_id,
        kind: "TRANSFER",
        my_new_role: "MEMBER",
        confirm: true,
        password: PASSWORD,
      }),
    );
  });

  it("« Retour » revient à l'étape 1 en conservant le genre, et vide la case et le mot de passe", async () => {
    const { dialog } = await open();
    toStep2(dialog);
    fill(dialog);
    fireEvent.click(within(dialog).getByRole("button", { name: "Retour" }));
    expect(within(dialog).getByRole("radio", { name: /Ajouter un administrateur principal/ })).toBeChecked();
    fireEvent.click(within(dialog).getByRole("button", { name: "Continuer" }));
    expect(within(dialog).getByLabelText("Votre mot de passe")).toHaveValue("");
    expect(within(dialog).getByRole("checkbox", { name: "Je confirme cette proposition" })).not.toBeChecked();
  });

  it("« Annuler » ferme sans appel et rend le focus au bouton ⋯", async () => {
    const post = vi.spyOn(apiClient, "post");
    const { dialog } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(post).not.toHaveBeenCalled();
    await waitFor(() => expect(trigger("Paul M.")).toHaveFocus());
  });

  it("403 reauthentication_failed : erreur sous le champ, mot de passe vidé et refocalisé, case conservée", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(403, "reauthentication_failed"));
    const { dialog } = await open();
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    expect(await within(dialog).findByText("Mot de passe incorrect.")).toBeInTheDocument();
    const password = within(dialog).getByLabelText("Votre mot de passe");
    expect(password).toHaveValue("");
    await waitFor(() => expect(password).toHaveFocus());
    expect(within(dialog).getByRole("checkbox")).toBeChecked();
    expect(within(dialog).getByRole("button", { name: "Envoyer la proposition" })).toBeDisabled();
  });

  it("403 DENY_RELATION à la création : fenêtre fermée avec le texte de refus", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(403, "DENY_RELATION"));
    const { dialog } = await open();
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(toast.error).toHaveBeenCalledTimes(1);
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("hors ligne : « Proposer » inaccessible (menu désactivé avec la raison)", async () => {
    online.value = false;
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    expect(trigger("Paul M.")).toBeDisabled();
    expect(document.getElementById(trigger("Paul M.")?.getAttribute("aria-describedby") as string)).toHaveTextContent("Reconnectez-vous pour effectuer cette action.");
  });

  it("coupure pendant la proposition ouverte : « Envoyer » désactivé avec la raison, aucun appel", async () => {
    const post = vi.spyOn(apiClient, "post");
    const { dialog, refresh } = await open();
    toStep2(dialog);
    fill(dialog);
    const submit = within(dialog).getByRole("button", { name: "Envoyer la proposition" });
    expect(submit).toBeEnabled();
    online.value = false;
    refresh();
    expect(submit).toBeDisabled();
    expect(document.getElementById(submit.getAttribute("aria-describedby") as string)).toHaveTextContent("Reconnectez-vous pour effectuer cette action.");
    fireEvent.submit(submit.closest("form") as HTMLFormElement);
    expect(post).not.toHaveBeenCalled();
  });

  it("les lignes de choix sont des libellés englobants de 44 px ; après « Retour », le focus revient au choix courant", async () => {
    const { dialog } = await open();
    const transfer = within(dialog).getByRole("radio", { name: /Me remplacer/ });
    const row = transfer.closest("label") as HTMLElement;
    expect(row.className).toContain("min-h-11");
    expect(row).toHaveTextContent("Me remplacer");
    fireEvent.click(within(row).getByText("Me remplacer"));
    expect(transfer).toBeChecked();
    expect(within(dialog).getByRole("radio", { name: /^Membre/ }).closest("label")?.className).toContain("min-h-11");
    fireEvent.click(within(dialog).getByRole("button", { name: "Continuer" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Retour" }));
    await waitFor(() => expect(within(dialog).getByRole("radio", { name: /Me remplacer/ })).toHaveFocus());
  });

  it("409 nomination_already_open : message, bouton désactivé jusqu'à la fermeture, nominations rechargées", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(409, "nomination_already_open"));
    const { dialog } = await open();
    const get = vi.mocked(apiClient.get);
    const before = get.mock.calls.filter((c) => String(c[0]).endsWith("/primary-admin-nominations/")).length;
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    expect(
      await within(dialog).findByText(
        "Une nomination est déjà en cours pour cette personne, ou un remplacement est déjà en cours dans l'organisation. Consultez « À traiter ».",
      ),
    ).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    expect(within(dialog).getByRole("button", { name: "Envoyer la proposition" })).toBeDisabled();
    await waitFor(() => expect(get.mock.calls.filter((c) => String(c[0]).endsWith("/primary-admin-nominations/")).length).toBeGreaterThan(before));
  });

  it.each([
    ["400 invalid_nomination", apiError(400, "invalid_nomination"), "Cette personne est déjà administrateur principal."],
    ["404 member_not_found", apiError(404, "member_not_found"), "Cette personne ne fait plus partie de l'équipe."],
  ])("%s : fermeture, information, liste des membres rechargée", async (_label, error, text) => {
    vi.spyOn(apiClient, "post").mockRejectedValue(error);
    const { dialog } = await open();
    const get = vi.mocked(apiClient.get);
    const before = get.mock.calls.filter((c) => String(c[0]).endsWith("/members/")).length;
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith(text));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(get.mock.calls.filter((c) => String(c[0]).endsWith("/members/")).length).toBeGreaterThan(before));
  });

  it("403 DENY_PERMISSION : fermeture avec « Seul un administrateur principal en activité… »", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(apiError(403, "DENY_PERMISSION"));
    const { dialog } = await open();
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(toast.error).toHaveBeenCalledWith("Seul un administrateur principal en activité peut proposer une nomination.");
  });

  it.each([
    ["400 user_unavailable", apiError(400, "user_unavailable"), "Cette proposition n'est pas possible pour ce compte pour le moment."],
    ["400 password_required (inatteignable)", apiError(400, "password_required"), "Une erreur est survenue. Réessayez."],
    ["400 {my_new_role} (inatteignable)", apiError(400, undefined, {}, { my_new_role: ["Choix invalide."] }), "Une erreur est survenue. Réessayez."],
    ["403 DENY_SECURITY", apiError(403, "DENY_SECURITY"), "temporairement impossible"],
    ["403 DENY_OBJECT_STATE", apiError(403, "DENY_OBJECT_STATE"), "n'est plus dans un état qui permet cette action"],
    ["réseau coupé", { isAxiosError: true, message: "Network Error" }, "Connexion perdue. La proposition a peut-être été envoyée : vérifiez « À traiter » avant de réessayer."],
  ])("%s : message dans la fenêtre, qui reste ouverte, choix conservés", async (_label, error, text) => {
    vi.spyOn(apiClient, "post").mockRejectedValue(error);
    const { dialog } = await open();
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    expect(await within(dialog).findByText(new RegExp(text.replace(/[.()«»?]/g, "\\$&")))).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(within(dialog).getByRole("checkbox")).toBeChecked();
  });

  it("429 : message de patience, bouton désactivé, aucune relance automatique", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(apiError(429, undefined, { "retry-after": "600" }));
    const { dialog } = await open();
    toStep2(dialog);
    fill(dialog);
    send(dialog);
    expect(await within(dialog).findByText("Trop de tentatives. Réessayez dans quelques minutes.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    expect(within(dialog).getByRole("button", { name: "Envoyer la proposition" })).toBeDisabled();
    expect(post).toHaveBeenCalledTimes(1);
  });
});

describe("le mot de passe de ressaisie n'est jamais conservé", () => {
  const NETWORK = { isAxiosError: true, message: "Network Error" };
  const noTrace = () => {
    expect(JSON.stringify({ ...localStorage })).not.toContain(PASSWORD);
    expect(JSON.stringify({ ...sessionStorage })).not.toContain(PASSWORD);
    expect(window.location.href).not.toContain(PASSWORD);
  };
  const fillRole = async () => {
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Luc D.");
    await pick("Luc D.", "Changer le rôle");
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("radio", { name: /^Administrateur(?! principal)/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer le rôle" }));
    fireEvent.click(within(dialog).getByRole("checkbox"));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirmer le changement" }));
    return dialog;
  };
  let lastClient: QueryClient | undefined;
  const fillNominate = async () => {
    lastClient = renderPanel("OWNER", MANAGE).client;
    await screen.findByText("Paul M.");
    await pick("Paul M.", "Proposer comme administrateur principal");
    const dialog = await screen.findByRole("dialog", { name: "Proposer Paul M. comme administrateur principal" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /Me remplacer/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Continuer" }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Je confirme cette proposition" }));
    fireEvent.change(within(dialog).getByLabelText("Votre mot de passe"), { target: { value: PASSWORD } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Envoyer la proposition" }));
    return dialog;
  };

  it.each([
    ["réseau coupé", NETWORK],
    ["500", apiError(500)],
    ["400 {role}", apiError(400, undefined, {}, { role: ["Ce rôle n'est pas valide."] })],
  ])("changement de rôle, %s : champ vidé, rien dans le DOM ni les stockages", async (_label, error) => {
    const patch = vi.spyOn(apiClient, "patch").mockRejectedValue(error);
    const dialog = await fillRole();
    await waitFor(() => expect(patch).toHaveBeenCalled());
    await waitFor(() => expect(document.body.innerHTML).not.toContain(PASSWORD));
    const field = within(dialog).queryByLabelText("Votre mot de passe");
    if (field) expect(field).toHaveValue("");
    noTrace();
  });

  it.each([
    ["réseau coupé", NETWORK],
    ["500", apiError(500)],
  ])("proposition, %s : champ vidé et bouton désactivé, rien dans le DOM ni les stockages", async (_label, error) => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(error);
    const dialog = await fillNominate();
    await waitFor(() => expect(post).toHaveBeenCalled());
    await waitFor(() => expect(within(dialog).getByLabelText("Votre mot de passe")).toHaveValue(""));
    expect(within(dialog).getByRole("button", { name: "Envoyer la proposition" })).toBeDisabled();
    expect(document.body.innerHTML).not.toContain(PASSWORD);
    noTrace();
  });

  it("une fenêtre de proposition rouverte après un échec repart de l'étape 1, case et mot de passe vides", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const dialog = await fillNominate();
    await within(dialog).findByText(/Connexion perdue/);
    fireEvent.click(within(dialog).getByRole("button", { name: "Retour" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await pick("Paul M.", "Proposer comme administrateur principal");
    const reopened = await screen.findByRole("dialog", { name: "Proposer Paul M. comme administrateur principal" });
    expect(within(reopened).queryByLabelText("Votre mot de passe")).not.toBeInTheDocument();
    fireEvent.click(within(reopened).getByRole("radio", { name: /Ajouter un administrateur principal/ }));
    fireEvent.click(within(reopened).getByRole("button", { name: "Continuer" }));
    expect(within(reopened).getByLabelText("Votre mot de passe")).toHaveValue("");
    expect(within(reopened).getByRole("checkbox", { name: "Je confirme cette proposition" })).not.toBeChecked();
  });

  it("succès de la proposition : aucune trace du mot de passe (stockages, DOM, URL, caches de requêtes et de mutations)", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: nominationOf(ADMIN, { kind: "TRANSFER", initiator_new_role: "ADMIN" }) });
    await fillNominate();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    noTrace();
    expect(document.body.innerHTML).not.toContain(PASSWORD);
    const client = lastClient as QueryClient;
    expect(JSON.stringify(client.getQueryCache().getAll().map((q) => [q.queryKey, q.state.data]))).not.toContain(PASSWORD);
    await waitFor(() => expect(JSON.stringify(client.getMutationCache().getAll().map((m) => m.state.variables))).not.toContain(PASSWORD));
  });
});

describe("retirer un membre (E6d)", () => {
  const open = async (members = TEAM) => {
    const view = renderPanel("OWNER", MANAGE, members);
    await screen.findByText("Paul M.");
    await pick("Paul M.", "Retirer de l'équipe");
    const dialog = await screen.findByRole("alertdialog", { name: "Retirer Paul M. de l'équipe ?" });
    return { ...view, dialog };
  };

  it("texte explicatif, pas de mot de passe, focus initial « Annuler »", async () => {
    const { dialog } = await open();
    expect(within(dialog).getByText(/perdra immédiatement l'accès à l'organisation/)).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Votre mot de passe")).not.toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Annuler" })).toHaveFocus());
  });

  it("succès (204) : DELETE sans corps, toast, annonce, focus sur le titre de la liste", async () => {
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ status: 204, data: "" });
    const { dialog, onAnnounce } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Retirer" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(`accounts/organizations/${ORG}/members/${ADMIN.membership_id}/`));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(toast.success).toHaveBeenCalledWith("Paul M. a été retiré de l'équipe.");
    expect(onAnnounce).toHaveBeenCalledWith("Paul M. a été retiré de l'équipe.");
    await waitFor(() => expect(screen.getByRole("heading", { name: "Membres de l'équipe" })).toHaveFocus());
  });

  it("404 member_not_found : même issue qu'un succès, avec une information", async () => {
    vi.spyOn(apiClient, "delete").mockRejectedValue(apiError(404, "member_not_found"));
    const { dialog } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Retirer" }));
    await waitFor(() => expect(toast.info).toHaveBeenCalledWith("Cette personne ne fait plus partie de l'équipe."));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it.each([
    ["409 owner_must_be_demoted", apiError(409, "owner_must_be_demoted"), "Cette personne est administrateur principal. Changez d'abord son rôle, puis retirez-la."],
    ["409 last_owner", apiError(409, "last_owner"), "Une organisation doit toujours avoir au moins un administrateur principal."],
    ["409 last_effective_owner", apiError(409, "last_effective_owner"), "Cette organisation a des offres actives"],
    ["400 use_leave", apiError(400, "use_leave"), "Pour quitter l'organisation, utilisez la carte"],
    ["réseau coupé", { isAxiosError: true, message: "Network Error" }, "Connexion perdue."],
  ])("%s : message dans la fenêtre, qui reste ouverte", async (_label, error, text) => {
    vi.spyOn(apiClient, "delete").mockRejectedValue(error);
    const { dialog } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Retirer" }));
    expect(await within(dialog).findByText(new RegExp(text))).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("429 : message de patience et bouton désactivé", async () => {
    vi.spyOn(apiClient, "delete").mockRejectedValueOnce(apiError(429, undefined, { "retry-after": "600" }));
    const { dialog } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Retirer" }));
    expect(await within(dialog).findByText("Trop de tentatives. Réessayez dans quelques minutes.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Retirer" })).toBeDisabled();
  });

  it("DENY_PERMISSION : fenêtre fermée", async () => {
    vi.spyOn(apiClient, "delete").mockRejectedValue(apiError(403, "DENY_PERMISSION"));
    const { dialog } = await open();
    fireEvent.click(within(dialog).getByRole("button", { name: "Retirer" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(toast.error).toHaveBeenCalled();
  });
});

describe("états de la liste", () => {
  it("chargement : squelettes (aria-busy) ; aucune carte avant la réponse", () => {
    vi.spyOn(apiClient, "get").mockReturnValue(new Promise(() => undefined));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MembersPanel org={{ id: ORG, my_role: "OWNER", capabilities: MANAGE }} onAnnounce={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(document.querySelector("[aria-busy='true']")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("erreur : message et « Réessayer » qui recharge", async () => {
    // Seules les lectures de membres comptent (la liste des nominations est une requête à part)
    let memberCalls = 0;
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (String(url).endsWith("/primary-admin-nominations/")) return { data: { count: 0, next: null, previous: null, results: [] } };
      memberCalls += 1;
      if (memberCalls === 1) throw apiError(429);
      return page(TEAM);
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MembersPanel org={{ id: ORG, my_role: "OWNER", capabilities: MANAGE }} onAnnounce={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Impossible de charger l'équipe.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    expect(await screen.findByText("Paul M.")).toBeInTheDocument();
    expect(memberCalls).toBe(2);
  });

  it("vide : message dédié", async () => {
    renderPanel("OWNER", MANAGE, []);
    expect(await screen.findByText("Aucun membre à afficher.")).toBeInTheDocument();
  });

  it("« Voir plus de membres » charge la page suivante ; un échec garde la liste et affiche un message", async () => {
    const responses = [() => page([ME_OWNER, ADMIN], "http://x/?page=2"), () => Promise.reject(apiError(429)), () => page([EDITOR])];
    let memberCalls = 0;
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (String(url).endsWith("/primary-admin-nominations/")) return { data: { count: 0, next: null, previous: null, results: [] } };
      return responses[memberCalls++]();
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MembersPanel org={{ id: ORG, my_role: "OWNER", capabilities: MANAGE }} onAnnounce={vi.fn()} />
      </QueryClientProvider>,
    );
    await screen.findByText("Paul M.");
    fireEvent.click(screen.getByRole("button", { name: "Voir plus de membres" }));
    expect(await screen.findByText("Impossible de charger la suite de la liste.")).toBeInTheDocument();
    expect(screen.getByText("Paul M.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Voir plus de membres" }));
    expect(await screen.findByText("Jean T.")).toBeInTheDocument();
    expect(memberCalls).toBe(3);
    expect(screen.queryByRole("button", { name: "Voir plus de membres" })).not.toBeInTheDocument();
  });

  it("hors ligne : liste conservée, menus désactivés avec la raison affichée", async () => {
    online.value = false;
    renderPanel("OWNER", MANAGE);
    await screen.findByText("Paul M.");
    expect(trigger("Paul M.")).toBeDisabled();
    expect(screen.getByText("Reconnectez-vous pour effectuer cette action.")).toBeInTheDocument();
    const hint = trigger("Paul M.")?.getAttribute("aria-describedby") as string;
    expect(document.getElementById(hint)).toHaveTextContent("Reconnectez-vous pour effectuer cette action.");
  });
});

import type { AssignableRole, InvitableRole, MembershipScope, OrganizationMember, OrganizationRole, Uuid } from "@/api/types";
import i18n from "@/i18n";
import { describeApiError, getApiErrorCode, isNetworkError } from "@/lib/api-errors";
import { apiErrorMessage, httpStatus, isRateLimited, retryAfterSeconds } from "@/lib/errors";

/** Actions possibles sur la ligne d'un membre (écran Équipe, L1-01). */
export type TeamAction = "changeRole" | "nominate" | "remove";

/** Ordre d'affichage des rôles (contrat L1-01 §7.1) : du plus large au plus restreint, Membre en dernier. */
export const ORGANIZATION_ROLES: readonly OrganizationRole[] = ["OWNER", "ADMIN", "EDITOR", "ANALYST", "MEMBER"];

interface Actor {
  role: OrganizationRole;
  capabilities: readonly string[];
}

/**
 * Actions proposées à l'acteur sur un membre (spec D2 §4.3). Le serveur reste l'arbitre : ce tri évite seulement de proposer
 * une action vouée au refus. Seuls un administrateur principal (OWNER) et un administrateur gèrent l'équipe : éditeur, analyste
 * et membre n'ont aucun menu. « Proposer comme administrateur principal » : acteur OWNER, cible non OWNER, sans nomination
 * ouverte qui la vise déjà (`openNominationTargets`). Aucun blocage préventif sur le « dernier administrateur principal »
 * (`last_owner`, `last_effective_owner` : refus serveur). Aucune notion de plan ou de paiement : seuls le rôle et les capacités
 * comptent (règle 2).
 */
export function memberActions(
  actor: Actor,
  target: Pick<OrganizationMember, "role" | "is_self" | "membership_id">,
  openNominationTargets: ReadonlySet<Uuid> = new Set(),
): TeamAction[] {
  if (target.is_self) return [];
  const canRoles = actor.capabilities.includes("org.manage_roles");
  const canMembers = actor.capabilities.includes("org.manage_members");
  const actions: TeamAction[] = [];
  if (actor.role === "OWNER") {
    if (canRoles) actions.push("changeRole");
    if (canRoles && target.role !== "OWNER" && !openNominationTargets.has(target.membership_id)) actions.push("nominate");
    // Un administrateur principal ne se retire pas : il faut d'abord changer son rôle (409 owner_must_be_demoted)
    if (canMembers && target.role !== "OWNER") actions.push("remove");
  } else if (actor.role === "ADMIN") {
    if (target.role === "OWNER") return [];
    if (canRoles) actions.push("changeRole");
    if (canMembers) actions.push("remove");
  }
  return actions;
}

/** Un administrateur voit la ligne d'un administrateur principal sans menu : le texte « Réservé aux administrateurs principaux » l'explique. */
export const isOwnersOnlyRow = (actor: Actor, target: Pick<OrganizationMember, "role" | "is_self">) =>
  actor.role === "ADMIN" && target.role === "OWNER" && !target.is_self;

/**
 * Rôles proposés par « Changer le rôle » (spec D2 §5.1) : Administrateur, Éditeur, Analyste, Membre. **Jamais Administrateur
 * principal**, quel que soit l'acteur : on le devient par une nomination acceptée (`400 use_primary_admin_nomination` sinon).
 * Seuls un administrateur principal et un administrateur changent un rôle ; les autres rôles n'ont aucun choix.
 */
export const assignableRoles = (actorRole: OrganizationRole): AssignableRole[] =>
  actorRole === "OWNER" || actorRole === "ADMIN" ? ["ADMIN", "EDITOR", "ANALYST", "MEMBER"] : [];

/**
 * Rôles proposés à l'invitation (spec D2 §7.1), du moins au plus privilégié : ce que l'émetteur peut déléguer.
 * Administrateur principal et administrateur : Membre, Analyste, Éditeur, Administrateur (ce dernier avec confirmation requise).
 * Jamais Administrateur principal (nomination seulement). Autres rôles : aucun (bouton Inviter absent). Le serveur reste l'arbitre
 * (`400 invitation_role_not_allowed`).
 */
export const invitableRoles = (actorRole: OrganizationRole): InvitableRole[] =>
  actorRole === "OWNER" || actorRole === "ADMIN" ? ["MEMBER", "ANALYST", "EDITOR", "ADMIN"] : [];

/** Une invitation à ce rôle demande une confirmation par code après l'acceptation (contrat §7.4 : `requires_confirmation` pour ADMIN). */
export const roleRequiresConfirmation = (role: InvitableRole) => role === "ADMIN";

/** Mot de passe et confirmation exigés : seulement la rétrogradation d'un Administrateur principal (contrat §7.2, spec D2 §5.2). */
export const needsReauthentication = (currentRole: OrganizationRole, newRole: OrganizationRole) => newRole !== currentRole && currentRole === "OWNER";

/**
 * Libellé du périmètre d'une adhésion (spec D2 §2.4) : `ORGANIZATION` → « Toute l'organisation » ; toute autre valeur
 * (inatteignable en V1) → « Périmètre limité », sans inventer de détail. Affiché seulement, jamais choisi en V1.
 */
export const scopeLabel = (scope: Pick<MembershipScope, "type">, t: (key: string) => string): string =>
  scope.type === "ORGANIZATION" ? t("scope.ORGANIZATION") : t("scope.limited");

/** Issue d'un échec, telle que les fenêtres de l'écran Équipe la traitent. */
export type TeamFailure =
  /** 403 reauthentication_failed : erreur sous le champ mot de passe, la fenêtre reste ouverte. */
  | { kind: "reauth"; message: string }
  /** Le membre n'existe plus (404 member_not_found). */
  | { kind: "gone"; message: string }
  /** Refus d'autorisation (DENY_PERMISSION, DENY_RELATION) : fermeture et information. */
  | { kind: "denied"; message: string }
  /** 429 : bouton désactivé (`retryAfter` en secondes si le serveur l'indique). */
  | { kind: "rate"; message: string; retryAfter?: number }
  /** Erreur de champ DRF (`role`, `my_new_role`). */
  | { kind: "field"; field: string; message: string }
  /**
   * 409 primary_admin_change_requires_verification (D7, organisation à vérification renforcée) : message dans la fenêtre,
   * bouton de confirmation désactivé jusqu'à la fermeture. L'interface ne sait jamais d'avance si l'organisation est concernée.
   */
  | { kind: "verification"; message: string }
  /** Toute autre erreur : message dans la fenêtre, valeurs conservées. */
  | { kind: "form"; message: string };

const FIELDS = ["role", "my_new_role"] as const;

/** Classe une erreur d'API des routes d'équipe (changer le rôle, retirer) (texte tiré de l'i18n, jamais du `detail` du serveur pour les codes connus). */
export function classifyTeamError(error: unknown): TeamFailure {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return { kind: "form", message: t("team.networkLost") };
  if (isRateLimited(error)) return { kind: "rate", message: t("team.retryLater"), retryAfter: retryAfterSeconds(error) };
  const status = httpStatus(error);
  const code = getApiErrorCode(error);
  if (code === "reauthentication_failed") return { kind: "reauth", message: t("errors.code.reauthentication_failed") };
  if (code === "member_not_found") return { kind: "gone", message: t("team.alreadyGone") };
  if (code === "primary_admin_change_requires_verification") return { kind: "verification", message: t("errors.code.primary_admin_change_requires_verification") };
  if (status === 403 && (code === "DENY_PERMISSION" || code === "DENY_RELATION")) {
    return { kind: "denied", message: describeApiError(error, { inOrganization: true }) };
  }
  if (status === 400 && !code) {
    const data = (error as { response?: { data?: Record<string, unknown> } }).response?.data;
    const field = FIELDS.find((name) => Array.isArray(data?.[name]));
    if (field) return { kind: "field", field, message: apiErrorMessage(error) };
  }
  return { kind: "form", message: describeApiError(error, { inOrganization: true, demote: true }) };
}

/** Case de confirmation et mot de passe saisis dans une fenêtre sensible (état local, jamais persisté). */
export interface SensitiveConfirmValue {
  confirmed: boolean;
  password: string;
}

/** La confirmation est complète : case cochée et mot de passe saisi. */
export const isSensitiveConfirmComplete = (value: SensitiveConfirmValue) => value.confirmed && value.password.length > 0;

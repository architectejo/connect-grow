import type { NominationFallbackRole, PrimaryAdminNomination, Uuid } from "@/api/types";
import i18n from "@/i18n";
import { describeApiError, getApiErrorCode, isNetworkError } from "@/lib/api-errors";
import { httpStatus, isRateLimited, retryAfterSeconds } from "@/lib/errors";

// Nominations d'un Administrateur principal (contrat L1-01 §7.3, spec D2 §4.6, §6, §10) : fonctions pures, testées.

/** Statuts ouverts : seuls ceux-là sont affichés (aucun historique des nominations closes en V1, décision D2 n° 12). */
export const OPEN_NOMINATION_STATUSES = ["PENDING_ACCEPTANCE", "PENDING_REVIEW"] as const;

export const isOpenNomination = (nomination: Pick<PrimaryAdminNomination, "status">) =>
  (OPEN_NOMINATION_STATUSES as readonly string[]).includes(nomination.status);

/** Rôles de repli proposés à l'initiateur d'un remplacement (`my_new_role`), dans l'ordre d'affichage ; Administrateur par défaut. */
export const FALLBACK_ROLES: readonly NominationFallbackRole[] = ["ADMIN", "EDITOR", "ANALYST", "MEMBER"];

/** Appartenances visées par une nomination ouverte : badge « Proposé(e) administrateur principal », entrée de menu masquée. */
export const openNominationTargets = (nominations: readonly PrimaryAdminNomination[]): ReadonlySet<Uuid> =>
  new Set(nominations.filter(isOpenNomination).map((n) => n.target.membership_id));

/** Un remplacement (`TRANSFER`) est déjà ouvert dans la liste chargée : « Me remplacer » est désactivé (anticipe `nomination_already_open`). */
export const hasOpenTransfer = (nominations: readonly PrimaryAdminNomination[]) => nominations.some((n) => n.kind === "TRANSFER" && isOpenNomination(n));

/**
 * Groupes de la section « À traiter » (spec D2 §4.4) : d'abord les nominations qui me visent (`is_target_me`), puis les
 * autres (« Nominations en cours »), chacune dans l'ordre du serveur (du plus récent au plus ancien).
 */
export function splitNominations(nominations: readonly PrimaryAdminNomination[]) {
  const open = nominations.filter(isOpenNomination);
  return { forMe: open.filter((n) => n.is_target_me), others: open.filter((n) => !n.is_target_me) };
}

/** Issue d'un échec de création (E6f, spec D2 §6.4). */
export type CreateNominationFailure =
  /** 403 reauthentication_failed : sous le mot de passe (vidé, focus). */
  | { kind: "reauth"; message: string }
  /** 429 : bouton désactivé pendant `Retry-After`. */
  | { kind: "rate"; message: string; retryAfter?: number }
  /** 409 nomination_already_open : message, bouton désactivé jusqu'à la fermeture. */
  | { kind: "alreadyOpen"; message: string }
  /** Fermeture avec un toast d'information (invalid_nomination, member_not_found). */
  | { kind: "gone"; message: string }
  /** Fermeture avec un toast d'erreur (DENY_PERMISSION, DENY_RELATION). */
  | { kind: "denied"; message: string }
  /** Réseau coupé sans réponse : la proposition a peut-être été envoyée. */
  | { kind: "network"; message: string }
  | { kind: "form"; message: string };

export function classifyCreateNominationError(error: unknown): CreateNominationFailure {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return { kind: "network", message: t("team.nominate.network") };
  if (isRateLimited(error)) return { kind: "rate", message: t("team.retryLater"), retryAfter: retryAfterSeconds(error) };
  const status = httpStatus(error);
  const code = getApiErrorCode(error);
  switch (code) {
    case "reauthentication_failed":
      return { kind: "reauth", message: t("errors.code.reauthentication_failed") };
    case "nomination_already_open":
      return { kind: "alreadyOpen", message: t("errors.code.nomination_already_open") };
    case "invalid_nomination":
      return { kind: "gone", message: t("errors.code.invalid_nomination") };
    case "member_not_found":
      return { kind: "gone", message: t("team.alreadyGone") };
    case "user_unavailable":
      return { kind: "form", message: t("team.nominate.unavailable") };
    // Inatteignables avec ce dialogue (case et mot de passe exigés, genre et rôle choisis dans une liste fermée)
    case "confirmation_required":
    case "password_required":
      return { kind: "form", message: t("errors.generic") };
  }
  if (status === 403 && code === "DENY_PERMISSION") return { kind: "denied", message: t("team.nominate.denied") };
  if (status === 403 && code === "DENY_RELATION") return { kind: "denied", message: describeApiError(error, { inOrganization: true }) };
  if (status === 400 && !code) return { kind: "form", message: t("errors.generic") };
  return { kind: "form", message: describeApiError(error, { inOrganization: true }) };
}

/** Issue d'un échec de réponse (accepter, refuser, retirer mon acceptation) ou d'annulation (E6i, E6j, spec D2 §10). */
export type NominationActionFailure =
  /** 404 nomination_not_found, 409 nomination_not_pending : fermeture, toast « n'est plus en attente ». */
  | { kind: "gone"; message: string }
  /** 403 DENY_PERMISSION (annulation) : fermeture, toast d'erreur. */
  | { kind: "denied"; message: string }
  | { kind: "rate"; message: string; retryAfter?: number }
  | { kind: "form"; message: string };

export function classifyNominationActionError(error: unknown, action: "accept" | "decline" | "cancel"): NominationActionFailure {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return { kind: "form", message: action === "cancel" ? t("team.networkLost") : t("nomination.network") };
  if (isRateLimited(error)) return { kind: "rate", message: t("team.retryLater"), retryAfter: retryAfterSeconds(error) };
  const status = httpStatus(error);
  const code = getApiErrorCode(error);
  if (code === "nomination_not_found" || code === "nomination_not_pending") return { kind: "gone", message: t("nomination.gone") };
  if (code === "last_owner" || code === "last_effective_owner") return { kind: "form", message: t("nomination.accept.invariant") };
  if (code === "confirmation_required") return { kind: "form", message: t("errors.generic") };
  if (status === 403 && code === "DENY_PERMISSION") {
    return { kind: "denied", message: action === "cancel" ? t("nomination.cancel.denied") : describeApiError(error, { inOrganization: true }) };
  }
  if (status === 403 && code === "DENY_RELATION") return { kind: "denied", message: describeApiError(error, { inOrganization: true }) };
  return { kind: "form", message: describeApiError(error, { inOrganization: true }) };
}

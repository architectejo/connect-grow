import axios from "axios";
import i18n from "@/i18n";
import { apiErrorCode, apiErrorMessage, httpStatus, isRateLimited, rateLimitMessage } from "@/lib/errors";
import type { LostReason } from "@/lib/active-context";
import { quotaDenial, quotaDenialText } from "@/lib/quota";

/** Refus d'autorisation (403) du serveur (ADR 0006 §9). */
export const DENY_CODES = ["DENY_CONTEXT", "DENY_RELATION", "DENY_PERMISSION", "DENY_SECURITY", "DENY_OBJECT_STATE", "DENY_RESTRICTION"] as const;
export type DenyCode = (typeof DENY_CODES)[number];

/**
 * Les quatre codes qui peuvent signifier que le profil actif n'est plus utilisable (règle 9.1).
 * `DENY_RESTRICTION` n'en fait volontairement pas partie : une restriction ciblée ne fait jamais perdre le profil (spec L1-17 §6.1).
 */
export const CONTEXT_DENY_CODES = ["DENY_CONTEXT", "DENY_RELATION", "DENY_SECURITY", "DENY_OBJECT_STATE"] as const;
export type ContextDenyCode = (typeof CONTEXT_DENY_CODES)[number];

/** Codes métier de l'ADR 0006 (409/403/400) avec un texte dédié. */
const BUSINESS_CODES = [
  "last_owner",
  "phone_verification_required",
  "name_locked_by_verification",
  "nif_locked_by_verification",
  "seller_not_settable",
  "seller_contact_unavailable",
  "document_already_validated",
  "document_validated",
  "document_type_not_required",
  "document_limit_reached",
  "too_many_categories",
  "invalid_name",
  "invalid_logo",
  "provider_not_found",
  // Équipe d'une organisation (L1-01, contrat §1.2 à §1.4)
  "last_effective_owner",
  "owner_must_be_demoted",
  "reauthentication_failed",
  "member_not_found",
  "user_unavailable",
  "use_leave",
  "confirmation_required",
  "password_required",
  // Invitations d'organisation (L1-01, contrat §2)
  "invitation_invalid",
  "invitation_limit_reached",
  "invitation_not_found",
  "invitation_not_pending",
  "invitation_role_not_allowed",
  "already_member",
  // Invitations v2 (L1-01-B7, contrat §7.4 et §7.7)
  "account_review_required",
  "invitation_not_awaiting_confirmation",
  "already_awaiting_confirmation",
  "confirmation_code_required",
  "confirmation_code_invalid",
  "confirmation_code_exhausted",
  // Revue de création (L1-01-B8, contrat §7.4.1 et §7.7)
  "organization_under_review",
  // Nominations d'un Administrateur principal (L1-01-B9, contrat §7.2, §7.3 et §7.7)
  "use_primary_admin_nomination",
  "primary_admin_change_requires_verification",
  "invalid_nomination",
  "nomination_already_open",
  "nomination_not_found",
  "nomination_not_pending",
  // Suivi et publications d'une page (DEMO-A, contrat §1.3, §1.4, §2)
  "cannot_follow_own_context",
  "follow_limit_reached",
  "post_limit_reached",
  "not_following",
  "post_not_found",
  // Cycle de vie des organisations (L1-17, contrat §3 et §7)
  "closure_already_requested",
  "closure_not_pending",
  "organization_not_dormant",
  // Demande de modification du nom (L1-17-B5, contrat §4.3)
  "nothing_to_change",
  "not_applicable",
  "name_change_not_required",
  "name_change_already_open",
  "name_change_not_open",
  "name_change_request_not_found",
  // Back-office (L1-15)
  "feature_disabled",
  "second_factor_required",
] as const;
export type BusinessCode = (typeof BUSINESS_CODES)[number];

export const getApiErrorCode = apiErrorCode;

export const isDenyCode = (code: unknown): code is DenyCode => typeof code === "string" && (DENY_CODES as readonly string[]).includes(code);
export const isContextDenyCode = (code: unknown): code is ContextDenyCode =>
  typeof code === "string" && (CONTEXT_DENY_CODES as readonly string[]).includes(code);
const isBusinessCode = (code: unknown): code is BusinessCode => typeof code === "string" && (BUSINESS_CODES as readonly string[]).includes(code);

/** Erreur sans réponse du serveur (réseau coupé, délai dépassé). */
export const isNetworkError = (error: unknown) => axios.isAxiosError(error) && !error.response;

/** Raison de perte du profil correspondant à un code `DENY_*`. */
export function lostReasonFor(code: ContextDenyCode): LostReason {
  return code.replace("DENY_", "") as LostReason;
}

/** Clé i18n du message « profil perdu » (alerte persistante). */
export function lostMessageKey(reason: LostReason): string {
  if (reason === "left" || reason === "archived") return `errors.lost.${reason}`;
  if (reason === "org_suspended") return "errors.lost.suspended";
  if (reason === "org_closing") return "errors.lost.closing";
  if (reason === "org_archived") return "errors.lost.archivedByStatus";
  return `errors.deny.${reason}.lost`;
}

export interface DescribeOptions {
  /** Refus de permission : le profil actif est une organisation (texte « demandez à un propriétaire »). */
  inOrganization?: boolean;
  /** `last_owner` lors d'une rétrogradation ou d'un retrait (écran d'équipe, L1-01). */
  demote?: boolean;
  /** Texte de repli quand le code est inconnu. */
  fallback?: string;
  /**
   * Écran d'un acheteur ou d'un tiers : un refus de restriction ne dit jamais qu'une restriction existe (contrat L1-17 §0, §5 ;
   * règle 10). Le texte neutre de `seller_contact_unavailable` est affiché à sa place.
   */
  asBuyer?: boolean;
}

/** Mesures dont le refus a un texte dédié (`errors.restriction.<mesure>`) ; toute autre valeur donne le texte générique. */
const RESTRICTION_TEXT_MEASURES = ["PUBLICATION_BLOCK", "REVIEW_REPLY_BLOCK", "MESSAGING_BLOCK", "TEAM_CHANGES_BLOCK", "PROFILE_EDIT_BLOCK", "CONTACT_BLOCK"] as const;

/** Refus 403 `DENY_RESTRICTION` (restriction ciblée, membres seulement) ? */
export const isRestrictionDenial = (error: unknown) => httpStatus(error) === 403 && apiErrorCode(error) === "DENY_RESTRICTION";

/**
 * Clé `measure` d'un refus `DENY_RESTRICTION`, ou null (autre erreur, clé absente ou de type inattendu).
 * Valeur libre : elle ne sert qu'à choisir une clé i18n, jamais à être affichée.
 */
export function restrictionMeasure(error: unknown): string | null {
  if (!isRestrictionDenial(error)) return null;
  const measure = (error as { response?: { data?: { measure?: unknown } } }).response?.data?.measure;
  return typeof measure === "string" ? measure : null;
}

/** Clé i18n du texte d'un refus de restriction pour un membre. */
export function restrictionTextKey(measure: string | null): string {
  return (RESTRICTION_TEXT_MEASURES as readonly string[]).includes(measure ?? "") ? `errors.restriction.${measure}` : "errors.restriction.generic";
}

/**
 * Texte français d'une erreur d'API, tiré des clés i18n et non du `detail` du serveur (sans nom de profil).
 * Pour un refus qui concerne le profil actif, c'est le texte « action refusée », local à l'action : la décision
 * de quitter le profil est prise ailleurs, d'après la liste de `contexts/` (règle 9.1).
 */
export function describeApiError(error: unknown, options: DescribeOptions = {}): string {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return t("errors.network");
  const code = apiErrorCode(error);
  // `post_limit_reached` est un 429 métier (limite quotidienne) : son texte dédié prime sur « Trop de tentatives »
  if (isRateLimited(error) && code !== "post_limit_reached") return rateLimitMessage(error);
  // Quota du plan : jamais « accès refusé », le texte vient de la capacité, de la limite et de l'usage
  const denial = quotaDenial(error);
  if (denial) return quotaDenialText(denial);
  if (httpStatus(error) === 403 && isDenyCode(code)) {
    if (code === "DENY_PERMISSION") return t(options.inOrganization ? "errors.deny.PERMISSION.org" : "errors.deny.PERMISSION.generic");
    if (code === "DENY_RESTRICTION") return t(options.asBuyer ? "errors.code.seller_contact_unavailable" : restrictionTextKey(restrictionMeasure(error)));
    return t(`errors.deny.${code.replace("DENY_", "")}.action`);
  }
  if (isBusinessCode(code)) {
    return t(code === "last_owner" && options.demote ? "errors.code.last_owner_demote" : `errors.code.${code}`);
  }
  return apiErrorMessage(error, options.fallback);
}

/** Texte d'un refus d'accès à l'espace d'une organisation (clés `org.denied.*`), ou null si ce n'est pas un refus. */
export function organizationDeniedKey(error: unknown): string | null {
  if (httpStatus(error) !== 403) return null;
  switch (apiErrorCode(error)) {
    case "DENY_SECURITY":
      // Sans entrée dans `unavailable`, c'est le compte qui est limité : on n'affirme jamais une suspension d'organisation
      return "org.denied.accountRestricted";
    case "DENY_OBJECT_STATE":
      return "org.denied.archived";
    case "DENY_RELATION":
    case "DENY_CONTEXT":
    case "DENY_PERMISSION":
      return "org.denied.relation";
    default:
      return null;
  }
}

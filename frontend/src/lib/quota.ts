import type { EntitlementSummary } from "@/api/types";
import i18n from "@/i18n";
import { apiErrorCode, httpStatus } from "@/lib/errors";

// Logique pure des quotas des plans (ECA-03, contrat §10). Le serveur reste le seul juge : ce module ne sert qu'à
// prévenir (jauges, boutons désactivés) et à dire un refus avec la capacité, la limite et l'usage.

export type QuotaCapability = "CAP-PUB-LISTING" | "CAP-TEAM-MEMBER" | "CAP-PROMO-CREDIT";

/** Refus de quota : ce n'est pas un refus de permission (le profil actif n'est ni rechargé ni quitté). */
export const ENTITLEMENT_DENIED = "DENY_ENTITLEMENT";

/** Préfixe des récapitulatifs de droits : à invalider après tout ce qui change un usage. */
export const QUOTA_SUMMARY_KEY = ["billing", "summary"] as const;

const KINDS = { "CAP-PUB-LISTING": "listing", "CAP-TEAM-MEMBER": "team", "CAP-PROMO-CREDIT": "credit" } as const;
export type QuotaKind = (typeof KINDS)[QuotaCapability];
export const quotaKind = (capability: QuotaCapability): QuotaKind => KINDS[capability];
const isQuotaCapability = (code: unknown): code is QuotaCapability => typeof code === "string" && code in KINDS;

export interface QuotaState {
  capability: QuotaCapability;
  used: number;
  /** `null` : sans limite. */
  limit: number | null;
  atLimit: boolean;
  overLimit: boolean;
  upgradeAvailable: boolean;
  /** Vue sans droit de facturation (`scope = limited`) : aucun lien vers les formules. */
  limitedScope: boolean;
}

/**
 * Quota de type « occupation » (offres, membres). `null` = rien à montrer ni à bloquer : récapitulatif absent,
 * capacité non appliquée (`enforced` faux), usage ou limite inconnus.
 */
export function readQuota(summary: EntitlementSummary | undefined, capability: QuotaCapability): QuotaState | null {
  const item = summary?.capabilities?.find((c) => c.code === capability);
  if (!item || item.enforced !== true || typeof item.used !== "number") return null;
  const limit = item.unlimited ? null : item.limit;
  if (!item.unlimited && typeof limit !== "number") return null;
  return {
    capability,
    used: item.used,
    limit,
    atLimit: limit !== null && item.used >= limit,
    overLimit: limit !== null && item.used > limit,
    upgradeAvailable: item.upgrade_available === true,
    limitedScope: summary?.scope === "limited",
  };
}

export interface CreditState {
  limit: number | null;
  used: number | null;
  /** `null` : solde inconnu ou sans limite (rien n'est bloqué, le serveur décide). */
  remaining: number | null;
  unlimited: boolean;
  /** Échéance du lot qui porte le prochain crédit ; toujours `null` en vue limitée. */
  resetsAt: string | null;
  /** Plusieurs droits en cours : `resetsAt` ne vaut alors que pour une partie des crédits. */
  severalEntitlements: boolean;
  upgradeAvailable: boolean;
  limitedScope: boolean;
}

/**
 * Crédits de promotion. Un solde de crédits est toujours dû à un droit acheté : il ne dépend pas de `enforced`
 * (le serveur le laisse vrai même quotas désactivés ; un crédit absent ne peut pas être consommé).
 */
export function readCredits(summary: EntitlementSummary | undefined): CreditState | null {
  const item = summary?.capabilities?.find((c) => c.code === "CAP-PROMO-CREDIT");
  if (!item) return null;
  const limit = item.unlimited ? null : item.limit;
  const used = typeof item.used === "number" ? item.used : null;
  let remaining: number | null = null;
  if (!item.unlimited) {
    if (typeof item.remaining === "number") remaining = item.remaining;
    else if (limit === 0) remaining = 0;
    else if (typeof limit === "number" && used !== null) remaining = Math.max(limit - used, 0);
  }
  return {
    limit,
    used,
    remaining,
    unlimited: item.unlimited,
    resetsAt: item.resets_at ?? null,
    severalEntitlements: (summary?.current_entitlements?.length ?? 0) > 1,
    upgradeAvailable: item.upgrade_available === true,
    limitedScope: summary?.scope === "limited",
  };
}

/**
 * Formule sans aucun crédit (compte sans plan payant : `limit` 0). Ce n'est pas une limite atteinte, même si le serveur
 * répond `LIMIT_REACHED` : on propose seulement de payer.
 */
export const includesNoCredit = (credit: CreditState | null) => !!credit && !credit.unlimited && credit.limit === 0;

/** Vrai si le solde connu ne couvre pas la formule. Solde inconnu : rien n'est bloqué, le serveur décide. */
export const lacksCredits = (credit: CreditState | null, cost: number) => credit?.remaining != null && credit.remaining < cost;

/** Texte d'une limite atteinte ou dépassée : le même avant le clic (jauge) et après un refus du serveur. */
export function quotaLimitText(capability: QuotaCapability, limit: number | null, used: number | null): string {
  const t = i18n.t.bind(i18n);
  if (limit === null) return t("quota.generic");
  if (capability === "CAP-PROMO-CREDIT") {
    if (limit === 0) return t("quota.credit.none");
    return t(used !== null && used < limit ? "quota.credit.notEnough" : "quota.credit.full");
  }
  const kind = quotaKind(capability);
  if (used !== null && used > limit) return t(`quota.${kind}.over`, { count: limit, used });
  return t(`quota.${kind}.full`, { count: limit, used: used ?? limit });
}

export interface QuotaDenial {
  capability: QuotaCapability | null;
  limit: number | null;
  used: number | null;
  upgradeAvailable: boolean;
}

/** Bloc `entitlement` d'un 403 `DENY_ENTITLEMENT`, ou `null` si l'erreur est autre chose. */
export function quotaDenial(error: unknown): QuotaDenial | null {
  if (httpStatus(error) !== 403 || apiErrorCode(error) !== ENTITLEMENT_DENIED) return null;
  const block = (error as { response?: { data?: { entitlement?: Record<string, unknown> } } }).response?.data?.entitlement;
  const number = (value: unknown) => (typeof value === "number" ? value : null);
  return {
    capability: isQuotaCapability(block?.capability) ? block.capability : null,
    limit: number(block?.limit),
    used: number(block?.used),
    upgradeAvailable: block?.upgrade_available === true,
  };
}

export function quotaDenialText(denial: QuotaDenial | null): string {
  if (!denial?.capability) return i18n.t("quota.generic");
  return quotaLimitText(denial.capability, denial.limit, denial.used);
}

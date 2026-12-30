import type { Payment, PaymentMethod, Promotion, Purchase, SponsoredSlot } from "@/api/types";
import i18n from "@/i18n";
import { describeApiError, isNetworkError } from "@/lib/api-errors";
import { apiErrorCode, httpStatus } from "@/lib/errors";

// Logique pure des paiements et promotions (contrats L1-11/L1-12 et DEMO-C). Rien ici ne persiste un numéro de téléphone.

export const PAYMENT_METHODS: readonly PaymentMethod[] = ["MPESA", "ORANGE_MONEY", "AIRTEL_MONEY"];

/** Suivi d'un paiement : une lecture toutes les 3 s, pendant 10 minutes au plus (contrat §3). */
export const POLL_INTERVAL_MS = 3000;
export const POLL_MAX_MS = 10 * 60 * 1000;
const RATE_LIMITED_INTERVAL_MS = 15_000;

// --- Numéro Mobile Money ---

const MSISDN = /^\+243\d{9}$/;

/** Accepte les saisies courantes (`081 000 0001`, `243…`) et renvoie `+243XXXXXXXXX`, ou null si invalide. */
export function normalizeMsisdn(input: string): string | null {
  const compact = input.replace(/[\s.\-()]/g, "");
  const full = /^0\d{9}$/.test(compact) ? `+243${compact.slice(1)}` : /^243\d{9}$/.test(compact) ? `+${compact}` : compact;
  return MSISDN.test(full) ? full : null;
}

// --- Idempotence ---

/** Clé conforme au contrat (8 à 100 caractères `[A-Za-z0-9_:.-]`). */
export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // Contexte non sécurisé (http sur le réseau local) : randomUUID absent
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** L'issue est inconnue (réseau, débit, serveur) : la même intention doit repartir avec la même clé. */
export function keepsIdempotencyKey(error: unknown): boolean {
  const status = httpStatus(error);
  return status === undefined || status === 429 || status >= 500;
}

// --- Statuts : le « payé » ne vient que du serveur (règle 7) ---

export type PaymentView = "pending" | "checking" | "paid" | "failed" | "expired" | "cancelled";

export function paymentView(payment: Pick<Payment, "status" | "status_reason" | "is_paid">): PaymentView {
  if (payment.is_paid) return "paid";
  switch (payment.status) {
    case "RECONCILIATION_REQUIRED":
      return "checking";
    case "INITIATED":
      return payment.status_reason === "provider_timeout" ? "checking" : "pending";
    case "FAILED":
      return "failed";
    case "EXPIRED":
      return "expired";
    case "CANCELLED":
      return "cancelled";
    default:
      // PENDING, ou un « SUCCESSFUL » sans `is_paid` : jamais présenté comme payé
      return "pending";
  }
}

/** Reste-t-il quelque chose à attendre pour un achat de plan ? */
export function purchaseNeedsPolling(purchase: Purchase | undefined): boolean {
  const payment = purchase?.payment;
  if (!purchase || !payment) return false;
  if (!payment.is_final) return true;
  // Payé : on attend encore l'activation du droit
  return payment.is_paid && purchase.entitlement?.status === "PENDING";
}

export function promotionNeedsPolling(promotion: Promotion | undefined): boolean {
  if (!promotion || promotion.status !== "PENDING_PAYMENT") return false;
  return !promotion.payment?.is_final || promotion.payment.is_paid;
}

/** Intervalle de lecture, ou false pour arrêter (état final, objet introuvable ou refusé). */
export function pollInterval(needsPolling: boolean, error: unknown, expired: boolean): number | false {
  if (expired) return false;
  const status = httpStatus(error);
  if (status === 403 || status === 404) return false;
  if (!needsPolling) return false;
  return status === 429 ? RATE_LIMITED_INTERVAL_MS : POLL_INTERVAL_MS;
}

// --- Intercalation des emplacements sponsorisés ---

export type ResultEntry<T> = { kind: "organic"; item: T } | { kind: "sponsored"; slot: SponsoredSlot };

/**
 * Au plus 1 emplacement après chaque bloc COMPLET de `everyN` résultats ; une liste entière (`complete`) de moins de
 * `everyN` résultats en reçoit un seul, à la fin (ECA-08). L'ordre organique n'est jamais modifié.
 */
export function interleaveSponsored<T>(
  organic: readonly T[],
  slots: readonly SponsoredSlot[],
  everyN: number,
  complete = true,
): ResultEntry<T>[] {
  const queue = everyN > 0 ? [...slots] : [];
  const out: ResultEntry<T>[] = [];
  organic.forEach((item, index) => {
    out.push({ kind: "organic", item });
    const slot = (index + 1) % everyN === 0 ? queue.shift() : undefined;
    if (slot) out.push({ kind: "sponsored", slot });
  });
  if (complete && organic.length > 0 && organic.length < everyN && queue.length > 0) out.push({ kind: "sponsored", slot: queue[0] });
  return out;
}

// --- Erreurs d'achat ---

const BILLING_CODES = [
  "payments_disabled",
  "product_not_found",
  "product_not_purchasable",
  "holder_not_eligible",
  "package_not_found",
  "package_not_purchasable",
  "target_not_promotable",
  "purchase_already_open",
  "promotion_already_open",
  "targeting_unreachable",
  "target_type_disabled",
  "package_not_creditable",
  "idempotency_conflict",
  "not_found",
] as const;

/** Objet déjà ouvert pour la même demande : l'écran mène à son suivi au lieu d'en créer un autre. */
export function openObjectPath(error: unknown): string | null {
  const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  const code = apiErrorCode(error);
  if (code === "purchase_already_open" && typeof data?.purchase_id === "string") return `/billing/purchases/${data.purchase_id}`;
  if (code === "promotion_already_open" && typeof data?.promotion_id === "string") return `/billing/promotions/${data.promotion_id}`;
  return null;
}

/** Texte français d'un refus d'achat, d'après le code et non le `detail` du serveur. */
export function describeBillingError(error: unknown): string {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return t("pay.errors.network");
  const code = apiErrorCode(error);
  if (code === "DENY_PERMISSION") return t("pay.errors.permission");
  const known = BILLING_CODES.find((c) => c === code);
  if (known) return t(`pay.errors.${known}`);
  const data = (error as { response?: { data?: { payment?: { msisdn?: unknown; method?: unknown } } } } | null)?.response?.data;
  if (data?.payment?.msisdn) return t("pay.form.phoneInvalid");
  if (data?.payment?.method) return t("pay.errors.method");
  return describeApiError(error);
}

// --- Droits d'affichage ---

interface BillingActor {
  type: "USER" | "PROVIDER" | "ORGANIZATION";
  role: string | null;
  capabilities: string[];
  confirmed: boolean;
}

/**
 * Masquage seulement (le serveur décide). Personnel et prestataire : le titulaire. Organisation : acheter = Administrateur
 * principal ; voir = Administrateur principal et Administrateur. Les capacités `billing.*` priment si le serveur les envoie.
 */
export function billingAccess(active: BillingActor): { canView: boolean; canBuy: boolean } {
  if (active.type !== "ORGANIZATION" || !active.confirmed) return { canView: true, canBuy: true };
  if (active.capabilities.some((c) => c.startsWith("billing."))) {
    return { canView: active.capabilities.includes("billing.view"), canBuy: active.capabilities.includes("billing.purchase") };
  }
  return { canView: active.role === "OWNER" || active.role === "ADMIN", canBuy: active.role === "OWNER" };
}

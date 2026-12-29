import type {
  ActiveContext,
} from "@/contexts/ActiveContextContext";
import type {
  CampaignCard,
  CampaignFormValues,
  Currency,
  Donation,
  DonationStatus,
  ManagedCampaign,
  ServiceSubscription,
  SubscriptionPeriod,
  SubscriptionStatus,
} from "@/api/types";
import i18n from "@/i18n";
import { describeApiError, isNetworkError } from "@/lib/api-errors";
import { describeBillingError } from "@/lib/billing";
import { apiErrorCode } from "@/lib/errors";
import { normalizePrice, toApiDateTime } from "@/lib/events";
import { formatPrice } from "@/lib/format";

// Logique pure des campagnes ONG, des dons et des abonnements aux services (contrat DEMO-H).
// Règles : aucune commission affichée ni promise (6) ; un paiement n'est réussi que sur confirmation du serveur (7) ;
// statuts indépendants (8) ; jamais de liste publique de donateurs, anonymat respecté (10).

export const CURRENCIES: readonly Currency[] = ["USD", "CDF"];
export const SUBSCRIPTION_PERIODS: readonly SubscriptionPeriod[] = ["MONTHLY", "QUARTERLY", "ANNUAL"];
export const MAX_DONATION_MESSAGE = 300;

const DAY_MS = 24 * 60 * 60 * 1000;

// --- Jauge et échéance ---

/** Jauge plafonnée à 100 : le serveur renvoie un pourcentage non plafonné (un objectif peut être dépassé). */
export function gaugePercent(campaign: Pick<CampaignCard, "progress_percent">): number {
  const value = Number(campaign.progress_percent);
  return Number.isFinite(value) ? Math.min(100, Math.max(0, Math.round(value))) : 0;
}

/** Jours restants (arrondis au-dessus) ; 0 quand l'échéance est passée. */
export function daysRemaining(endsAt: string, now: number = Date.now()): number {
  const end = new Date(endsAt).getTime();
  if (Number.isNaN(end)) return 0;
  return Math.max(0, Math.ceil((end - now) / DAY_MS));
}

export const isCampaignOpenForDonations = (campaign: Pick<CampaignCard, "donations_open" | "status">): boolean =>
  campaign.status === "ACTIVE" && campaign.donations_open;

// --- Don ---

export type AmountCheck = { ok: true; amount: string } | { ok: false; reason: "invalid" | "below" | "above" };

/** Montant libre saisi (virgule ou point, 2 décimales au plus) contre les bornes de la campagne. */
export function checkDonationAmount(input: string, min: string, max: string): AmountCheck {
  const amount = normalizePrice(input);
  if (amount === null) return { ok: false, reason: "invalid" };
  const value = Number(amount);
  if (value < Number(min) || value <= 0) return { ok: false, reason: "below" };
  if (value > Number(max)) return { ok: false, reason: "above" };
  return { ok: true, amount };
}

export const donationMessageTooLong = (message: string): boolean => message.length > MAX_DONATION_MESSAGE;

/** Tant que le serveur n'a pas confirmé, on relit le don : jamais de succès déduit côté client (règle 7). */
export const donationNeedsPolling = (donation: Pick<Donation, "status"> | undefined): boolean => donation?.status === "PENDING_PAYMENT";

/** Le serveur a confirmé le don (seul état où l'on remercie). */
export const isDonationConfirmed = (status: DonationStatus): boolean => status === "CONFIRMED";

/** Le paiement est signalé réussi mais le don n'est pas encore enregistré : on attend le statut du don. */
export const isDonationFinalizing = (donation: Pick<Donation, "status" | "payment">): boolean =>
  donation.status === "PENDING_PAYMENT" && !!donation.payment?.is_paid;

// --- Abonnements ---

/** Faut-il relire l'abonnement ? Première période ou renouvellement en attente de la confirmation du serveur. */
export function subscriptionNeedsPolling(subscription: ServiceSubscription | undefined): boolean {
  if (!subscription) return false;
  if (subscription.status === "PENDING_PAYMENT") return true;
  const latest = subscription.charges[0];
  return latest?.status === "PENDING_PAYMENT";
}

/** Période en attente de paiement (renouvellement demandé), s'il y en a une. */
export const pendingCharge = (subscription: ServiceSubscription) => subscription.charges.find((c) => c.status === "PENDING_PAYMENT") ?? null;

/** Le bouton de renouvellement n'apparaît que si le serveur l'autorise et qu'aucune période n'attend déjà son paiement. */
export const canShowRenew = (subscription: ServiceSubscription): boolean => subscription.can_renew && !pendingCharge(subscription);

export const isSubscriptionLate = (status: SubscriptionStatus): boolean => status === "PAST_DUE";

/** Abonnement résilié mais dont l'accès court encore jusqu'à la fin de la période payée. */
export const hasAccessUntilEnd = (subscription: Pick<ServiceSubscription, "status" | "has_access" | "current_period_end">): boolean =>
  subscription.status === "CANCELLED" && subscription.has_access && !!subscription.current_period_end;

// --- Droits d'affichage (le serveur décide ; ceci masque seulement des boutons inutiles) ---

type Actor = Pick<ActiveContext, "type" | "orgType" | "role" | "confirmed">;
type CampaignActor = Pick<ActiveContext, "type" | "orgType" | "confirmed" | "capabilities" | "restrictedCapabilities">;

export interface CampaignAccess {
  canView: boolean;
  canPublish: boolean;
  canEdit: boolean;
  canWithdraw: boolean;
  canSeeDonors: boolean;
}

const campaignRights = (has: (capability: string) => boolean): CampaignAccess => ({
  canView: has("campaign.view_internal"),
  canPublish: has("campaign.publish"),
  canEdit: has("campaign.edit"),
  canWithdraw: has("campaign.withdraw"),
  canSeeDonors: has("campaign.view_donors"),
});

/**
 * Espace des campagnes : profil organisation de type ONG, puis les capacités `campaign.*` servies par le serveur. Une capacité
 * retirée par une mesure compte comme détenue : le bouton reste, le refus du serveur dit quelle mesure s'applique. Tant que le
 * serveur n'a pas confirmé le profil, rien n'est masqué.
 */
export function campaignAccess(active: CampaignActor): CampaignAccess {
  if (active.type !== "ORGANIZATION" || (active.orgType && active.orgType !== "ONG")) return campaignRights(() => false);
  if (!active.confirmed) return campaignRights(() => true);
  return campaignRights((capability) => active.capabilities.includes(capability) || active.restrictedCapabilities.includes(capability));
}

/** Formules d'abonnement : organisation ou prestataire. Lecture : tous sauf Membre ; écriture : Administrateur principal, Administrateur, Éditeur. */
export function planAccess(active: Actor): { canView: boolean; canWrite: boolean } {
  if (active.type !== "ORGANIZATION" && active.type !== "PROVIDER") return { canView: false, canWrite: false };
  if (active.type === "PROVIDER" || !active.confirmed || !active.role) return { canView: true, canWrite: true };
  return { canView: active.role !== "MEMBER", canWrite: active.role === "OWNER" || active.role === "ADMIN" || active.role === "EDITOR" };
}

// --- Formulaire de campagne ---

export interface CampaignDraft {
  title: string;
  description: string;
  fundsUse: string;
  goalAmount: string;
  currency: Currency;
  startsAt: string;
  endsAt: string;
  donationsEnabled: boolean;
}

export type CampaignFormErrors = Partial<Record<"title" | "description" | "fundsUse" | "goalAmount" | "startsAt" | "endsAt", string>>;

/** Après publication, l'objectif, la devise, le titre et le début sont figés ; la fin ne peut que reculer vers plus tard. */
export const isCampaignLocked = (campaign?: Pick<ManagedCampaign, "status">): boolean => !!campaign && campaign.status !== "DRAFT";

/** Erreurs par champ (clés `giving.campaigns.form.errors.*`) ; objet vide si tout est valide. Bornes du contrat A6. */
export function validateCampaignDraft(draft: CampaignDraft, locked = false, now: number = Date.now()): CampaignFormErrors {
  const errors: CampaignFormErrors = {};
  const title = draft.title.trim();
  const description = draft.description.trim();
  const fundsUse = draft.fundsUse.trim();
  if (!locked && (title.length < 5 || title.length > 150)) errors.title = "title";
  if (description.length < 20 || description.length > 5000) errors.description = "description";
  if (fundsUse.length < 10 || fundsUse.length > 1000) errors.fundsUse = "fundsUse";
  if (!locked) {
    const goal = normalizePrice(draft.goalAmount);
    if (goal === null || Number(goal) <= 0) errors.goalAmount = "goalAmount";
    if (draft.startsAt && !toApiDateTime(draft.startsAt)) errors.startsAt = "startsAt";
  }
  const end = toApiDateTime(draft.endsAt);
  if (!end) errors.endsAt = "endsAt";
  else if (new Date(end).getTime() <= now) errors.endsAt = "endsInPast";
  else if (!locked && !errors.startsAt && draft.startsAt && draft.endsAt <= draft.startsAt) errors.endsAt = "endsBeforeStart";
  return errors;
}

/** Corps de l'API. Les champs figés après publication sont omis (le serveur les refuserait en 400). */
export function campaignPayload(draft: CampaignDraft, image: File | null, locked = false): Partial<CampaignFormValues> {
  return {
    ...(locked ? {} : { title: draft.title.trim(), goal_amount: normalizePrice(draft.goalAmount) ?? "0.00", currency: draft.currency, starts_at: toApiDateTime(draft.startsAt) || null }),
    description: draft.description.trim(),
    funds_use: draft.fundsUse.trim(),
    ends_at: toApiDateTime(draft.endsAt),
    donations_enabled: draft.donationsEnabled,
    ...(image ? { image } : {}),
  };
}

/** JSON, ou multipart quand une image est jointe. */
export function campaignRequestBody(values: Partial<CampaignFormValues>): FormData | Record<string, unknown> {
  if (!values.image) {
    const { image: _image, ...json } = values;
    return json;
  }
  const form = new FormData();
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) continue;
    if (value === null) form.append(key, "");
    else form.append(key, value instanceof File ? value : String(value));
  }
  return form;
}

// --- Formulaire de formule d'abonnement ---

export interface PlanDraft {
  name: string;
  description: string;
  price: string;
  currency: Currency;
  period: SubscriptionPeriod;
}

export type PlanFormErrors = Partial<Record<"name" | "description" | "price", string>>;

export function validatePlanDraft(draft: PlanDraft, locked = false): PlanFormErrors {
  const errors: PlanFormErrors = {};
  const name = draft.name.trim();
  if (name.length < 3 || name.length > 80) errors.name = "name";
  if (draft.description.trim().length > 1000) errors.description = "description";
  if (!locked) {
    const price = normalizePrice(draft.price);
    if (price === null || Number(price) <= 0) errors.price = "price";
  }
  return errors;
}

/** Prix, devise et périodicité sont omis une fois qu'une souscription existe (`locked`). */
export function planPayload(draft: PlanDraft, locked = false) {
  return {
    name: draft.name.trim(),
    description: draft.description.trim(),
    ...(locked ? {} : { price: normalizePrice(draft.price) ?? "0.00", currency: draft.currency, period: draft.period }),
  };
}

// --- Liens ---

export const campaignPath = (id: string) => `/campaigns/${id}`;
export const donationPath = (id: string) => `/campaigns/donations/${id}`;
export const subscriptionPath = (id: string) => `/subscriptions/${id}`;
export const planPath = (id: string) => `/subscriptions/plans/${id}`;
export const ownerPlansPath = (type: string, id: string) => `/subscriptions/owners/${type}/${id}`;

// --- Erreurs ---

const GIVING_CODES = [
  "idempotency_key_required",
  "amount_below_minimum",
  "amount_above_maximum",
  "currency_mismatch",
  "campaign_not_open",
  "donations_paused",
  "too_many_pending_donations",
  "idempotency_conflict",
  "donations_disabled",
  "payments_disabled",
  "organizer_context_required",
  "ngo_required",
  "campaign_not_editable",
  "campaign_not_publishable",
  "organization_not_public",
  "campaign_not_closable",
  "amount_not_accepted",
  "plan_inactive",
  "already_subscribed",
  "subscription_not_renewable",
  "renewal_not_open",
  "renewal_pending",
  "subscription_not_cancellable",
  "subscriptions_disabled",
  "owner_not_public",
  "plan_locked",
  "plan_limit_reached",
  "not_found",
] as const;

/** Texte français d'un refus, d'après le code d'erreur et non le `detail` du serveur. */
export function describeGivingError(error: unknown, currency?: Currency): string {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return t("giving.errors.network");
  const code = apiErrorCode(error);
  if (code === "DENY_PERMISSION") return t("giving.errors.permission");
  if (code === "DENY_SECURITY") return t("giving.errors.restricted");
  const known = GIVING_CODES.find((c) => c === code);
  if (known) {
    const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
    const raw = known === "amount_below_minimum" ? data?.minimum : known === "amount_above_maximum" ? data?.maximum : undefined;
    const value = typeof raw === "string" || typeof raw === "number" ? formatPrice(raw, currency ?? "USD") : "";
    return t(`giving.errors.${known}`, { value });
  }
  const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  if (data && typeof data === "object" && "payment" in data) return describeBillingError(error);
  if (data && typeof data === "object" && ["title", "description", "funds_use", "goal_amount", "ends_at", "starts_at", "name", "price", "message", "amount"].some((k) => k in data)) {
    return t("giving.errors.invalidField");
  }
  return describeApiError(error);
}

/** Campagne arrêtée par le personnel : sa photo est conservée, l'ONG ne peut plus la retirer (contrat A6). */
export const isCampaignPhotoKept = (campaign: Pick<ManagedCampaign, "status" | "status_reason">): boolean =>
  campaign.status === "SUSPENDED" || campaign.status_reason === "closed_by_staff";

/** Refus de retirer la photo. Le retrait seul n'entre en conflit qu'avec une décision du personnel ; une coupure ne parle pas de paiement. */
export function describePhotoRemovalError(error: unknown): string {
  if (apiErrorCode(error) === "campaign_not_editable") return i18n.t("campaigns.manage.photoKept");
  return isNetworkError(error) ? describeApiError(error) : describeGivingError(error);
}

/** Corps de l'erreur `invalid` d'un champ précis (ex. date de fin déjà passée), pour une phrase dédiée. */
export function hasFieldError(error: unknown, field: string): boolean {
  const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  return !!data && typeof data === "object" && field in data;
}

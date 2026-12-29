import { describe, expect, it } from "vitest";
import "@/i18n";
import type { ServiceSubscription } from "@/api/types";
import { isCacheableApiContent, isGivingPrivateRequest } from "./cache-rules";
import { isContextScopedRequest } from "./context-header";
import { isContextDependentQuery } from "./active-context";
import {
  campaignAccess,
  campaignPayload,
  canShowRenew,
  checkDonationAmount,
  daysRemaining,
  describeGivingError,
  donationMessageTooLong,
  donationNeedsPolling,
  gaugePercent,
  hasAccessUntilEnd,
  isDonationFinalizing,
  planAccess,
  planPayload,
  subscriptionNeedsPolling,
  validateCampaignDraft,
  validatePlanDraft,
  type CampaignDraft,
} from "./giving";

const NOW = new Date("2026-12-07T10:00:00+01:00").getTime();
const draft: CampaignDraft = {
  title: "Des livres pour Makala",
  description: "Une campagne pour équiper une bibliothèque de quartier.",
  fundsUse: "Achat de livres et de rayonnages.",
  goalAmount: "2000",
  currency: "USD",
  startsAt: "",
  endsAt: "2027-02-28T23:59",
  donationsEnabled: true,
};
const err = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data, headers: {} } });

describe("jauge et échéance", () => {
  it("plafonne la jauge à 100 et ignore les valeurs absurdes", () => {
    expect(gaugePercent({ progress_percent: 17 })).toBe(17);
    expect(gaugePercent({ progress_percent: 340 })).toBe(100);
    expect(gaugePercent({ progress_percent: -3 })).toBe(0);
    expect(gaugePercent({ progress_percent: Number.NaN })).toBe(0);
  });

  it("compte les jours restants, jamais en dessous de zéro", () => {
    expect(daysRemaining("2026-12-17T10:00:00+01:00", NOW)).toBe(10);
    expect(daysRemaining("2026-12-07T12:00:00+01:00", NOW)).toBe(1);
    expect(daysRemaining("2026-12-01T10:00:00+01:00", NOW)).toBe(0);
    expect(daysRemaining("pas une date", NOW)).toBe(0);
  });
});

describe("montant d'un don", () => {
  it("accepte un montant libre dans les bornes, virgule ou point", () => {
    expect(checkDonationAmount("25", "1.00", "5000.00")).toEqual({ ok: true, amount: "25.00" });
    expect(checkDonationAmount("12,5", "1.00", "5000.00")).toEqual({ ok: true, amount: "12.50" });
  });

  it("refuse un montant invalide, trop bas ou trop haut", () => {
    expect(checkDonationAmount("", "1.00", "5000.00")).toEqual({ ok: false, reason: "invalid" });
    expect(checkDonationAmount("abc", "1.00", "5000.00")).toEqual({ ok: false, reason: "invalid" });
    expect(checkDonationAmount("1.234", "1.00", "5000.00")).toEqual({ ok: false, reason: "invalid" });
    expect(checkDonationAmount("0.50", "1.00", "5000.00")).toEqual({ ok: false, reason: "below" });
    expect(checkDonationAmount("0", "0", "5000.00")).toEqual({ ok: false, reason: "below" });
    expect(checkDonationAmount("5000.01", "1.00", "5000.00")).toEqual({ ok: false, reason: "above" });
  });

  it("limite le message à 300 caractères", () => {
    expect(donationMessageTooLong("a".repeat(300))).toBe(false);
    expect(donationMessageTooLong("a".repeat(301))).toBe(true);
  });
});

describe("statuts : jamais de succès déduit côté client", () => {
  it("relit un don tant qu'il est en attente de paiement, pas après", () => {
    expect(donationNeedsPolling({ status: "PENDING_PAYMENT" })).toBe(true);
    expect(donationNeedsPolling({ status: "CONFIRMED" })).toBe(false);
    expect(donationNeedsPolling({ status: "CANCELLED" })).toBe(false);
    expect(donationNeedsPolling(undefined)).toBe(false);
  });

  it("un paiement réussi sur un don encore en attente reste « en cours d'enregistrement »", () => {
    const paid = { is_paid: true } as never;
    expect(isDonationFinalizing({ status: "PENDING_PAYMENT", payment: paid })).toBe(true);
    expect(isDonationFinalizing({ status: "CONFIRMED", payment: paid })).toBe(false);
    expect(isDonationFinalizing({ status: "PENDING_PAYMENT", payment: null })).toBe(false);
  });

  const subscription = (over: Partial<ServiceSubscription> = {}): ServiceSubscription => ({
    id: "s1", status: "ACTIVE", status_reason: "", plan: { id: "p1", name: "Maintenance", owner: { type: "ORGANIZATION", id: "o1", display_name: "Démo", photo: null } },
    price: "30.00", currency: "USD", period: "MONTHLY", current_period_start: "2026-12-01T00:00:00+01:00", current_period_end: "2027-01-01T00:00:00+01:00",
    has_access: true, renewal_open_from: "2026-12-25T00:00:00+01:00", can_renew: false, can_cancel: true, cancelled_at: null, created_at: "2026-12-01T00:00:00+01:00", charges: [], ...over,
  });
  const charge = (status: "PAID" | "PENDING_PAYMENT") => ({ id: "c1", sequence: 1, status, amount: "30.00", currency: "USD" as const, period_start: null, period_end: null, paid_at: null, payment: null });

  it("relit un abonnement en attente ou dont une période attend son paiement", () => {
    expect(subscriptionNeedsPolling(subscription({ status: "PENDING_PAYMENT" }))).toBe(true);
    expect(subscriptionNeedsPolling(subscription({ charges: [charge("PENDING_PAYMENT")] }))).toBe(true);
    expect(subscriptionNeedsPolling(subscription({ charges: [charge("PAID")] }))).toBe(false);
    expect(subscriptionNeedsPolling(undefined)).toBe(false);
  });

  it("n'offre le renouvellement que si le serveur l'autorise et qu'aucune période n'attend déjà", () => {
    expect(canShowRenew(subscription({ can_renew: true }))).toBe(true);
    expect(canShowRenew(subscription({ can_renew: false }))).toBe(false);
    expect(canShowRenew(subscription({ can_renew: true, charges: [charge("PENDING_PAYMENT")] }))).toBe(false);
  });

  it("un abonnement résilié garde son accès jusqu'à la fin de la période payée", () => {
    expect(hasAccessUntilEnd(subscription({ status: "CANCELLED" }))).toBe(true);
    expect(hasAccessUntilEnd(subscription({ status: "CANCELLED", has_access: false }))).toBe(false);
    expect(hasAccessUntilEnd(subscription({ status: "ACTIVE" }))).toBe(false);
  });
});

describe("formulaire de campagne", () => {
  it("accepte un brouillon valide", () => {
    expect(validateCampaignDraft(draft, false, NOW)).toEqual({});
  });

  it("signale chaque champ hors bornes (contrat A6)", () => {
    const errors = validateCampaignDraft({ ...draft, title: "abc", description: "court", fundsUse: "court", goalAmount: "0", endsAt: "" }, false, NOW);
    expect(Object.keys(errors).sort()).toEqual(["description", "endsAt", "fundsUse", "goalAmount", "title"]);
  });

  it("refuse une fin dans le passé ou avant le début", () => {
    expect(validateCampaignDraft({ ...draft, endsAt: "2026-12-01T10:00" }, false, NOW).endsAt).toBe("endsInPast");
    expect(validateCampaignDraft({ ...draft, startsAt: "2027-03-01T10:00" }, false, NOW).endsAt).toBe("endsBeforeStart");
  });

  it("après publication, n'envoie plus titre, objectif, devise ni début", () => {
    const body = campaignPayload(draft, null, true);
    expect(body).not.toHaveProperty("title");
    expect(body).not.toHaveProperty("goal_amount");
    expect(body).not.toHaveProperty("currency");
    expect(body).not.toHaveProperty("starts_at");
    expect(body.ends_at).toBe("2027-02-28T23:59:00+01:00");
    const created = campaignPayload(draft, null, false);
    expect(created).toMatchObject({ title: "Des livres pour Makala", goal_amount: "2000.00", currency: "USD", starts_at: null });
  });
});

describe("formulaire de formule d'abonnement", () => {
  const plan = { name: "Maintenance", description: "", price: "30", currency: "USD" as const, period: "MONTHLY" as const };
  it("valide le nom et le prix", () => {
    expect(validatePlanDraft(plan)).toEqual({});
    expect(validatePlanDraft({ ...plan, name: "ab", price: "0" })).toEqual({ name: "name", price: "price" });
  });
  it("omet prix, devise et périodicité une fois la formule verrouillée", () => {
    expect(planPayload(plan, true)).toEqual({ name: "Maintenance", description: "" });
    expect(planPayload(plan)).toMatchObject({ price: "30.00", currency: "USD", period: "MONTHLY" });
  });
});

describe("droits d'affichage", () => {
  const actor = (over: object) => ({ type: "ORGANIZATION" as const, orgType: "ONG" as const, role: "OWNER" as const, confirmed: true, ...over });
  const campaignActor = (capabilities: string[], over: object = {}) => ({ ...actor(over), capabilities, restrictedCapabilities: [] as string[] });
  const NOTHING = { canView: false, canPublish: false, canEdit: false, canWithdraw: false, canSeeDonors: false };
  const EVERYTHING = { canView: true, canPublish: true, canEdit: true, canWithdraw: true, canSeeDonors: true };

  it.each([
    ["campaign.view_internal", "canView"],
    ["campaign.publish", "canPublish"],
    ["campaign.edit", "canEdit"],
    ["campaign.withdraw", "canWithdraw"],
    ["campaign.view_donors", "canSeeDonors"],
  ])("campagnes : %s n'ouvre que %s", (capability, right) => {
    expect(campaignAccess(campaignActor([capability]))).toEqual({ ...NOTHING, [right]: true });
  });

  it("campagnes : ONG seulement ; les capacités offer.* et org.edit_profile n'ouvrent plus rien", () => {
    const own = ["campaign.view_internal", "campaign.publish", "campaign.edit", "campaign.withdraw", "campaign.view_donors"];
    expect(campaignAccess(campaignActor(["offer.view_internal", "offer.publish", "offer.edit", "org.edit_profile"]))).toEqual(NOTHING);
    expect(campaignAccess(campaignActor(own, { orgType: "ENTREPRISE" }))).toEqual(NOTHING);
    expect(campaignAccess(campaignActor(own, { type: "USER", orgType: null, role: null }))).toEqual(NOTHING);
  });

  it("campagnes : une capacité retirée par une mesure reste affichée ; profil non confirmé, rien n'est masqué", () => {
    const restricted = { ...campaignActor(["campaign.view_internal"]), restrictedCapabilities: ["campaign.publish", "campaign.edit", "campaign.withdraw", "campaign.view_donors"] };
    expect(campaignAccess(restricted)).toEqual(EVERYTHING);
    expect(campaignAccess(campaignActor([], { confirmed: false }))).toEqual(EVERYTHING);
  });
  it("formules : organisation ou prestataire ; l'éditeur écrit, le membre ne voit pas", () => {
    expect(planAccess(actor({ role: "EDITOR" }))).toEqual({ canView: true, canWrite: true });
    expect(planAccess(actor({ role: "ANALYST" }))).toEqual({ canView: true, canWrite: false });
    expect(planAccess(actor({ role: "MEMBER" }))).toEqual({ canView: false, canWrite: false });
    expect(planAccess(actor({ type: "PROVIDER", orgType: null, role: null }))).toEqual({ canView: true, canWrite: true });
    expect(planAccess(actor({ type: "USER", orgType: null, role: null }))).toEqual({ canView: false, canWrite: false });
  });
});

describe("erreurs en français", () => {
  it("traduit d'après le code, avec les bornes du serveur", () => {
    expect(describeGivingError(err(400, { code: "amount_below_minimum", minimum: "1.00" }), "USD")).toMatch(/minimum.*1 \$/);
    expect(describeGivingError(err(409, { code: "campaign_not_open" }))).toMatch(/n'accepte pas de don/);
    expect(describeGivingError(err(409, { code: "already_subscribed" }))).toMatch(/déjà un abonnement/);
    expect(describeGivingError(err(503, { code: "donations_disabled" }))).toMatch(/momentanément indisponibles/);
    expect(describeGivingError(err(403, { code: "DENY_PERMISSION" }))).toMatch(/rôle/);
    expect(describeGivingError({ isAxiosError: true })).toMatch(/réponse n'est pas arrivée/);
  });
});

describe("règles de transport et de cache", () => {
  const url = (path: string) => new URL(`http://x/api/v1/${path}`);
  it("dons, espace ONG, abonnements et abonnés ne sont jamais mis en cache", () => {
    for (const path of ["campaigns/donations/", "campaigns/donations/abc/", "campaigns/manage/", "campaigns/manage/abc/donations/", "campaigns/staff/", "subscriptions/mine/", "subscriptions/mine/abc/", "subscriptions/manage/plans/abc/subscribers/"]) {
      expect(isGivingPrivateRequest({ url: url(path) }), path).toBe(true);
    }
  });
  it("les campagnes et formules publiques n'en font pas partie", () => {
    for (const path of ["campaigns/", "campaigns/abc/", "subscriptions/plans/", "subscriptions/plans/abc/"]) {
      expect(isGivingPrivateRequest({ url: url(path) }), path).toBe(false);
      expect(isCacheableApiContent({ url: url(path), request: new Request(url(path)) }), path).toBe(false);
    }
  });
  it("X-Context : « mes campagnes » et « mes formules » seulement ; dons et abonnements restent personnels", () => {
    expect(isContextScopedRequest("get", "campaigns/manage/")).toBe(true);
    expect(isContextScopedRequest("post", "campaigns/manage/")).toBe(true);
    expect(isContextScopedRequest("get", "subscriptions/manage/plans/")).toBe(true);
    expect(isContextScopedRequest("post", "subscriptions/manage/plans/")).toBe(true);
    for (const [method, path] of [["get", "campaigns/manage/abc/"], ["post", "campaigns/manage/abc/publish/"], ["get", "campaigns/manage/abc/donations/"], ["post", "campaigns/abc/donations/"], ["get", "campaigns/donations/"], ["post", "subscriptions/plans/abc/subscribe/"], ["get", "subscriptions/mine/"], ["patch", "subscriptions/manage/plans/abc/"]] as const) {
      expect(isContextScopedRequest(method, path), `${method} ${path}`).toBe(false);
    }
  });
  it("l'espace de gestion est réinitialisé au changement de profil, pas les dons ni les abonnements", () => {
    expect(isContextDependentQuery(["campaigns", "manage", "list", ""])).toBe(true);
    expect(isContextDependentQuery(["subscriptions", "manage", "plans"])).toBe(true);
    expect(isContextDependentQuery(["campaigns", "donations", "mine"])).toBe(false);
    expect(isContextDependentQuery(["campaigns", "list", "active", ""])).toBe(false);
    expect(isContextDependentQuery(["subscriptions", "mine", "list", ""])).toBe(false);
  });
});

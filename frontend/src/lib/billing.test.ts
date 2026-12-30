import { describe, expect, it } from "vitest";
import type { Payment, Promotion, Purchase, SponsoredSlot } from "@/api/types";
import { isContextDependentQuery } from "@/lib/active-context";
import { isContextScopedRequest } from "@/lib/context-header";
import {
  billingAccess,
  describeBillingError,
  interleaveSponsored,
  keepsIdempotencyKey,
  newIdempotencyKey,
  normalizeMsisdn,
  openObjectPath,
  paymentView,
  pollInterval,
  promotionNeedsPolling,
  purchaseNeedsPolling,
} from "./billing";

const httpError = (status: number, data: Record<string, unknown> = {}) => ({ isAxiosError: true, response: { status, data, headers: {} } });
const payment = (status: Payment["status"], extra: Partial<Payment> = {}) =>
  ({ status, status_reason: "", is_paid: status === "SUCCESSFUL", is_final: ["SUCCESSFUL", "FAILED", "EXPIRED", "CANCELLED"].includes(status), ...extra }) as Payment;

describe("numéro Mobile Money", () => {
  it.each(["+243810000001", "243810000001", "0810000001", "+243 81 000 00 01"])("%s est normalisé", (input) => {
    expect(normalizeMsisdn(input)).toBe("+243810000001");
  });
  it.each(["", "810000001", "+33612345678", "+24381000000", "08100000012", "abc"])("« %s » est refusé", (input) => {
    expect(normalizeMsisdn(input)).toBeNull();
  });
});

describe("idempotence", () => {
  it("les clés respectent le format du contrat et diffèrent", () => {
    const key = newIdempotencyKey();
    expect(key).toMatch(/^[A-Za-z0-9_:.-]{8,100}$/);
    expect(newIdempotencyKey()).not.toBe(key);
  });
  it("conservée quand l'issue est inconnue, abandonnée après un refus définitif", () => {
    expect(keepsIdempotencyKey({ isAxiosError: true })).toBe(true);
    expect(keepsIdempotencyKey(httpError(429))).toBe(true);
    expect(keepsIdempotencyKey(httpError(500))).toBe(true);
    expect(keepsIdempotencyKey(httpError(503))).toBe(true);
    expect(keepsIdempotencyKey(httpError(409))).toBe(false);
    expect(keepsIdempotencyKey(httpError(400))).toBe(false);
  });
});

describe("statut du paiement (règle 7)", () => {
  it("« payé » seulement avec is_paid", () => {
    expect(paymentView(payment("SUCCESSFUL"))).toBe("paid");
    expect(paymentView(payment("SUCCESSFUL", { is_paid: false }))).toBe("pending");
    expect(paymentView(payment("PENDING"))).toBe("pending");
  });
  it("vérification en cours : rapprochement ou délai du fournisseur", () => {
    expect(paymentView(payment("RECONCILIATION_REQUIRED"))).toBe("checking");
    expect(paymentView(payment("INITIATED", { status_reason: "provider_timeout" }))).toBe("checking");
    expect(paymentView(payment("INITIATED"))).toBe("pending");
  });
});

describe("suivi : arrêt sur état final", () => {
  const purchase = (p: Payment, entitlement = "PENDING") => ({ payment: p, entitlement: { status: entitlement } }) as Purchase;
  it("achat : tant que non final, puis jusqu'à l'activation", () => {
    expect(purchaseNeedsPolling(purchase(payment("PENDING")))).toBe(true);
    expect(purchaseNeedsPolling(purchase(payment("RECONCILIATION_REQUIRED")))).toBe(true);
    expect(purchaseNeedsPolling(purchase(payment("SUCCESSFUL")))).toBe(true);
    expect(purchaseNeedsPolling(purchase(payment("SUCCESSFUL"), "ACTIVE"))).toBe(false);
    expect(purchaseNeedsPolling(purchase(payment("FAILED")))).toBe(false);
  });
  it("promotion : tant qu'elle attend le paiement", () => {
    const promotion = (status: string, p: Payment) => ({ status, payment: p }) as Promotion;
    expect(promotionNeedsPolling(promotion("PENDING_PAYMENT", payment("PENDING")))).toBe(true);
    expect(promotionNeedsPolling(promotion("PENDING_PAYMENT", payment("EXPIRED")))).toBe(false);
    expect(promotionNeedsPolling(promotion("ACTIVE", payment("SUCCESSFUL")))).toBe(false);
  });
  it("intervalle : 3 s, ralenti sur 429, arrêté après 404 ou expiration de la fenêtre", () => {
    expect(pollInterval(true, null, false)).toBe(3000);
    expect(pollInterval(true, httpError(429), false)).toBe(15000);
    expect(pollInterval(true, httpError(404), false)).toBe(false);
    expect(pollInterval(true, null, true)).toBe(false);
    expect(pollInterval(false, null, false)).toBe(false);
  });
});

describe("intercalation « Sponsorisé »", () => {
  const slots = ["a", "b", "c"].map((id) => ({ promotion_id: id }) as SponsoredSlot);
  const shape = (count: number, n = 5) =>
    interleaveSponsored(
      Array.from({ length: count }, (_, i) => i + 1),
      slots,
      n,
    ).map((e) => (e.kind === "organic" ? e.item : e.slot.promotion_id));

  it("un emplacement après chaque bloc complet de 5, ordre organique intact", () => {
    expect(shape(5)).toEqual([1, 2, 3, 4, 5, "a"]);
    expect(shape(11)).toEqual([1, 2, 3, 4, 5, "a", 6, 7, 8, 9, 10, "b", 11]);
  });
  it("liste courte : un seul emplacement, à la fin, et seulement si la liste est entière", () => {
    expect(shape(1)).toEqual([1, "a"]);
    expect(shape(4)).toEqual([1, 2, 3, 4, "a"]);
    expect(shape(0)).toEqual([]);
    expect(interleaveSponsored([1, 2], slots, 5, false).map((e) => e.kind)).toEqual(["organic", "organic"]);
  });
  it("sans every_n, aucun emplacement", () => {
    expect(shape(6, 0)).toEqual([1, 2, 3, 4, 5, 6]);
  });
});

describe("erreurs et droits", () => {
  it("textes dédiés d'après le code", () => {
    expect(describeBillingError(httpError(503, { code: "payments_disabled" }))).toMatch(/momentanément indisponibles/);
    expect(describeBillingError(httpError(400, { code: "targeting_unreachable" }))).toMatch(/ne serait jamais affichée/);
    expect(describeBillingError(httpError(403, { code: "DENY_PERMISSION" }))).toMatch(/Administrateur principal/);
    expect(describeBillingError({ isAxiosError: true })).toMatch(/sans double paiement/);
    expect(describeBillingError(httpError(400, { payment: { msisdn: ["x"] } }))).toMatch(/Numéro invalide/);
  });
  it("demande déjà ouverte : chemin de son suivi", () => {
    expect(openObjectPath(httpError(409, { code: "purchase_already_open", purchase_id: "p1" }))).toBe("/billing/purchases/p1");
    expect(openObjectPath(httpError(409, { code: "promotion_already_open", promotion_id: "m1" }))).toBe("/billing/promotions/m1");
    expect(openObjectPath(httpError(409, { code: "idempotency_conflict" }))).toBeNull();
  });
  it("organisation : l'Administrateur principal achète, l'Administrateur voit seulement", () => {
    const actor = { type: "ORGANIZATION" as const, capabilities: [], confirmed: true };
    expect(billingAccess({ ...actor, role: "OWNER" })).toEqual({ canView: true, canBuy: true });
    expect(billingAccess({ ...actor, role: "ADMIN" })).toEqual({ canView: true, canBuy: false });
    expect(billingAccess({ ...actor, role: "EDITOR" })).toEqual({ canView: false, canBuy: false });
    expect(billingAccess({ ...actor, type: "USER", role: null })).toEqual({ canView: true, canBuy: true });
  });
});

describe("profil actif", () => {
  it.each([
    ["get", "entitlements/summary/"],
    ["get", "entitlements/purchases/"],
    ["post", "entitlements/purchases/"],
    ["get", "payments/payments/"],
    ["get", "promotions/"],
    ["post", "promotions/"],
    ["get", "promotions/targets/event/abc/"],
  ])("%s %s envoie le profil", (method, url) => {
    expect(isContextScopedRequest(method, url)).toBe(true);
  });
  it.each(["entitlements/plans/", "promotions/packages/", "promotions/sponsored/", "promotions/abc/", "entitlements/purchases/abc/"])(
    "%s n'envoie pas le profil",
    (url) => {
      expect(isContextScopedRequest("get", url)).toBe(false);
    },
  );
  it("les données de facturation sont réinitialisées au changement de profil, pas le catalogue", () => {
    expect(isContextDependentQuery(["billing", "payments"])).toBe(true);
    expect(isContextDependentQuery(["catalog", "plans"])).toBe(false);
  });
});

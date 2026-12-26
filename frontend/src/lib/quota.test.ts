import { afterEach, describe, expect, it } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { EntitlementCapability, EntitlementSummary } from "@/api/types";
import { activeContextStore } from "@/lib/active-context";
import { describeApiError } from "@/lib/api-errors";
import { describeBillingError } from "@/lib/billing";
import { classifyConfirmInvitationError, classifyCreateInvitationError, classifyInvitationError, clearsTokenOnFailure } from "@/lib/invitations";
import { includesNoCredit, lacksCredits, quotaDenial, quotaLimitText, readCredits, readQuota } from "@/lib/quota";
import { tokenStorage } from "@/lib/tokens";

const line = (over: Partial<EntitlementCapability> = {}): EntitlementCapability => ({
  code: "CAP-PUB-LISTING",
  label: "Offres actives",
  limit_type: "COUNT",
  limit: 10,
  unlimited: false,
  level: null,
  used: 7,
  enforced: true,
  upgrade_available: true,
  ...over,
});
const summary = (item: EntitlementCapability, scope: "full" | "limited" = "full"): EntitlementSummary => ({
  holder: { type: "USER", id: "u1" },
  scope,
  capabilities: [item],
});
const denied = (entitlement: Record<string, unknown>) => ({
  response: { status: 403, data: { detail: "La limite incluse dans votre formule est atteinte pour cette action.", code: "DENY_ENTITLEMENT", entitlement }, headers: {} },
});
const listingDenied = denied({ capability: "CAP-PUB-LISTING", reason: "limit_reached", limit: 10, used: 10, upgrade_available: true });
const teamDenied = denied({ capability: "CAP-TEAM-MEMBER", reason: "limit_reached", limit: 3, used: 3, upgrade_available: false });

describe("readQuota", () => {
  it("sous la limite, à la limite, au-dessus", () => {
    expect(readQuota(summary(line()), "CAP-PUB-LISTING")).toMatchObject({ used: 7, limit: 10, atLimit: false, overLimit: false });
    expect(readQuota(summary(line({ used: 10 })), "CAP-PUB-LISTING")).toMatchObject({ atLimit: true, overLimit: false });
    expect(readQuota(summary(line({ used: 12 }), "limited"), "CAP-PUB-LISTING")).toMatchObject({ atLimit: true, overLimit: true, limitedScope: true });
  });

  it("illimité : jamais de blocage", () => {
    expect(readQuota(summary(line({ unlimited: true, limit: null, used: 500 })), "CAP-PUB-LISTING")).toMatchObject({ limit: null, atLimit: false });
  });

  it("rien à montrer : quota non appliqué, usage ou limite inconnus, récapitulatif absent ou inattendu", () => {
    expect(readQuota(summary(line({ enforced: false, used: 12 })), "CAP-PUB-LISTING")).toBeNull();
    expect(readQuota(summary(line({ enforced: undefined })), "CAP-PUB-LISTING")).toBeNull();
    expect(readQuota(summary(line({ used: null })), "CAP-PUB-LISTING")).toBeNull();
    expect(readQuota(summary(line({ limit: null })), "CAP-PUB-LISTING")).toBeNull();
    expect(readQuota(undefined, "CAP-PUB-LISTING")).toBeNull();
    expect(readQuota([] as unknown as EntitlementSummary, "CAP-PUB-LISTING")).toBeNull();
  });
});

describe("readCredits", () => {
  const credit = (over: Partial<EntitlementCapability>) => readCredits(summary(line({ code: "CAP-PROMO-CREDIT", ...over })));

  it("solde du serveur, ou calculé, ou inconnu", () => {
    expect(credit({ limit: 2, used: 1, remaining: 1, resets_at: "2027-01-12T00:00:00Z" })).toMatchObject({ remaining: 1, resetsAt: "2027-01-12T00:00:00Z" });
    expect(credit({ limit: 5, used: 2 })).toMatchObject({ remaining: 3 });
    expect(credit({ limit: 0, used: null })).toMatchObject({ remaining: 0 });
    expect(credit({ limit: 2, used: null, remaining: null })).toMatchObject({ remaining: null });
    expect(credit({ limit: null, unlimited: true, used: 4 })).toMatchObject({ remaining: null, unlimited: true });
  });

  it("le solde ne dépend pas de `enforced` : un crédit absent ne se consomme pas", () => {
    expect(credit({ limit: 0, used: 0, enforced: false })).toMatchObject({ remaining: 0 });
  });

  it("sans plan payant (limit 0, LIMIT_REACHED) : « aucun crédit », pas une limite atteinte", () => {
    const free = credit({ limit: 0, used: 0, remaining: 0, ui_state: "LIMIT_REACHED" });
    expect(includesNoCredit(free)).toBe(true);
    expect(includesNoCredit(credit({ limit: 2, used: 2, remaining: 0, ui_state: "LIMIT_REACHED" }))).toBe(false);
    expect(includesNoCredit(credit({ limit: null, unlimited: true }))).toBe(false);
    expect(includesNoCredit(null)).toBe(false);
    expect(lacksCredits(free, 1)).toBe(true);
    expect(lacksCredits(credit({ limit: 2, used: null, remaining: null }), 1)).toBe(false);
    expect(lacksCredits(null, 1)).toBe(false);
  });
});

describe("textes de limite et refus DENY_ENTITLEMENT", () => {
  it("texte fabriqué depuis la capacité, la limite et l'usage", () => {
    expect(quotaLimitText("CAP-PUB-LISTING", 10, 10)).toBe("Votre formule inclut 10 offres actives. Placez une offre dans la corbeille pour en publier une nouvelle.");
    expect(quotaLimitText("CAP-PUB-LISTING", 10, 12)).toBe(
      "Vous avez 12 offres actives pour 10 incluses. Vos offres restent en ligne ; il n'est simplement pas possible d'en ajouter.",
    );
    expect(quotaLimitText("CAP-TEAM-MEMBER", 3, 3)).toBe("Votre équipe a atteint le nombre de membres de sa formule (3 sur 3).");
    expect(quotaLimitText("CAP-PROMO-CREDIT", 0, 0)).toBe("Votre formule n'inclut pas de crédit de promotion.");
    expect(quotaLimitText("CAP-PROMO-CREDIT", 2, 2)).toBe("Vous avez utilisé tous les crédits de promotion de votre formule.");
    expect(quotaLimitText("CAP-PROMO-CREDIT", 2, 1)).toBe("Vos crédits de promotion restants ne suffisent pas pour cette formule.");
  });

  it("un refus de quota n'est jamais présenté comme un refus d'accès", () => {
    expect(describeApiError(listingDenied, { inOrganization: true })).toContain("Votre formule inclut 10 offres actives");
    expect(describeBillingError(teamDenied)).toContain("nombre de membres de sa formule");
    expect(describeApiError(denied({ capability: "CAP-FUTURE" }))).toBe("La limite incluse dans votre formule est atteinte pour cette action.");
    expect(quotaDenial({ response: { status: 403, data: { code: "DENY_PERMISSION" } } })).toBeNull();
    expect(quotaDenial(listingDenied)).toMatchObject({ capability: "CAP-PUB-LISTING", limit: 10, used: 10, upgradeAvailable: true });
  });

  it("invitation : création et confirmation reconnaissent le quota", () => {
    expect(classifyCreateInvitationError(teamDenied)).toMatchObject({ kind: "quota" });
    expect(classifyConfirmInvitationError(teamDenied)).toMatchObject({ kind: "quota" });
  });

  it("invité : team_full est neutre, sans chiffre, et le jeton est conservé", () => {
    const failure = classifyInvitationError({ response: { status: 409, data: { code: "team_full", detail: "x" }, headers: {} } });
    expect(failure).toEqual({ kind: "teamFull" });
    expect(clearsTokenOnFailure(failure.kind)).toBe(false);
  });
});

describe("récapitulatif d'une organisation lue par son chemin", () => {
  const ORG = "11111111-1111-4111-8111-111111111111";
  const OTHER = "22222222-2222-4222-8222-222222222222";

  afterEach(() => {
    activeContextStore.reset();
    localStorage.clear();
  });

  const sentHeader = async (headers?: Record<string, string>) => {
    let sent: unknown;
    await apiClient.get("entitlements/summary/", {
      headers,
      adapter: async (config) => {
        sent = config.headers["X-Context"];
        return { data: {}, status: 200, statusText: "OK", headers: {}, config };
      },
    });
    return sent;
  };

  it("l'en-tête nommé n'est pas remplacé par le profil actif ; sans lui, le profil actif est envoyé", async () => {
    tokenStorage.set("jeton");
    activeContextStore.set({ userId: "u1", type: "ORGANIZATION", id: OTHER, name: "Autre", role: "OWNER", orgType: null });
    expect(await sentHeader({ "X-Context": `ORGANIZATION:${ORG}` })).toBe(`ORGANIZATION:${ORG}`);
    expect(await sentHeader()).toBe(`ORGANIZATION:${OTHER}`);
  });
});

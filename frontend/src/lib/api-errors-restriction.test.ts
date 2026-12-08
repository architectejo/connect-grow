import { describe, expect, it } from "vitest";
import "@/i18n";
import i18n from "@/i18n";
import fixture from "@/api/__fixtures__/organization-lifecycle.json";
import { CONTEXT_DENY_CODES, DENY_CODES, describeApiError, isContextDenyCode, isDenyCode, isRestrictionDenial, lostMessageKey, restrictionMeasure } from "./api-errors";

const errorOf = (name: keyof typeof fixture) => {
  const row = fixture[name] as unknown as { status: number; body: unknown };
  return { response: { status: row.status, data: row.body, headers: {} } };
};
const t = (key: string) => i18n.t(key) as string;

describe("DENY_RESTRICTION (contrat L1-17 §0)", () => {
  it("est un code de refus, mais ne fait jamais perdre le profil actif", () => {
    expect(DENY_CODES).toContain("DENY_RESTRICTION");
    expect(isDenyCode("DENY_RESTRICTION")).toBe(true);
    expect(CONTEXT_DENY_CODES as readonly string[]).not.toContain("DENY_RESTRICTION");
    expect(isContextDenyCode("DENY_RESTRICTION")).toBe(false);
  });

  it("lit la clé `measure`, sinon null", () => {
    expect(isRestrictionDenial(errorOf("deny_restriction_publication"))).toBe(true);
    expect(restrictionMeasure(errorOf("deny_restriction_publication"))).toBe("PUBLICATION_BLOCK");
    expect(restrictionMeasure(errorOf("deny_restriction_no_measure"))).toBeNull();
    expect(restrictionMeasure(errorOf("seller_contact_unavailable"))).toBeNull();
    expect(restrictionMeasure(new Error("réseau"))).toBeNull();
  });

  it("un texte par mesure, jamais le `detail` du serveur", () => {
    expect(describeApiError(errorOf("deny_restriction_publication"))).toBe(t("errors.restriction.PUBLICATION_BLOCK"));
    for (const measure of ["REVIEW_REPLY_BLOCK", "MESSAGING_BLOCK", "TEAM_CHANGES_BLOCK", "PROFILE_EDIT_BLOCK", "CONTACT_BLOCK"]) {
      const error = { response: { status: 403, data: { detail: "texte du serveur", code: "DENY_RESTRICTION", measure }, headers: {} } };
      expect(describeApiError(error)).toBe(t(`errors.restriction.${measure}`));
      expect(describeApiError(error)).not.toBe("texte du serveur");
    }
  });

  it("mesure absente ou inconnue : texte générique", () => {
    expect(describeApiError(errorOf("deny_restriction_unknown_measure"))).toBe(t("errors.restriction.generic"));
    expect(describeApiError(errorOf("deny_restriction_no_measure"))).toBe(t("errors.restriction.generic"));
  });

  it("côté acheteur : texte neutre de `seller_contact_unavailable`, sans le mot « restreint »", () => {
    const text = describeApiError(errorOf("deny_restriction_publication"), { asBuyer: true });
    expect(text).toBe(t("errors.code.seller_contact_unavailable"));
    expect(text).not.toMatch(/restreint|restriction/i);
    expect(describeApiError(errorOf("seller_contact_unavailable"))).toBe(text);
  });

  it("raison de perte « fermeture en cours »", () => {
    expect(lostMessageKey("org_closing")).toBe("errors.lost.closing");
    expect(t("errors.lost.closing")).toMatch(/fermeture/);
  });
});

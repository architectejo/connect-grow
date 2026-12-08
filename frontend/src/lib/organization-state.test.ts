import { describe, expect, it } from "vitest";
import type { LifecycleStatus, RestrictionMeasure } from "@/api/types";
import { isCapabilityRestricted, isPastDate, orderedMeasures, organizationBadgeKinds, organizationStates } from "./organization-state";

const LIFECYCLES: LifecycleStatus[] = ["ACTIVE", "DORMANT", "CLOSING", "ARCHIVED"];

describe("organizationStates (spec L1-17 §2.2)", () => {
  for (const lifecycle of LIFECYCLES) {
    for (const suspended of [false, true]) {
      for (const targeted of [[], ["PUBLICATION_BLOCK", "CONTACT_BLOCK"]] as RestrictionMeasure[][]) {
        it(`${lifecycle} / suspendue ${suspended} / ${targeted.length} mesure(s) ciblée(s)`, () => {
          const measures: RestrictionMeasure[] = [...targeted, ...(suspended ? (["FULL_SUSPENSION"] as const) : [])];
          const states = organizationStates({ lifecycle_status: lifecycle, restrictions: { suspended, measures }, capabilities: ["org.view_restrictions"] });
          expect(states.lifecycle).toBe(lifecycle);
          expect(states.suspended).toBe(suspended);
          expect(states.targetedMeasures).toEqual(targeted.length ? ["PUBLICATION_BLOCK", "CONTACT_BLOCK"] : []);
          expect(states.canViewRestrictions).toBe(true);
        });
      }
    }
  }

  it("champs absents tolérés : ACTIVE, non suspendue, sans mesure", () => {
    expect(organizationStates({})).toEqual({ lifecycle: "ACTIVE", suspended: false, targetedMeasures: [], canViewRestrictions: false });
  });

  it("lit `lifecycle.status` d'un OrganizationInternal, et jamais le champ `status` déprécié", () => {
    expect(organizationStates({ lifecycle: { status: "DORMANT" }, status: "ARCHIVED" } as never).lifecycle).toBe("DORMANT");
    expect(organizationStates({ status: "SUSPENDED" } as never)).toMatchObject({ lifecycle: "ACTIVE", suspended: false });
  });

  it("une valeur de cycle de vie ou de mesure inconnue est ignorée sans planter", () => {
    const states = organizationStates({ lifecycle_status: "FUTURE" as never, restrictions: { suspended: false, measures: ["SOME_FUTURE_BLOCK", "REVIEW_REPLY_BLOCK"] as never } });
    expect(states.lifecycle).toBe("ACTIVE");
    expect(states.targetedMeasures).toEqual(["REVIEW_REPLY_BLOCK"]);
  });

  it("la suspension totale n'est jamais une mesure ciblée ; l'ordre est du plus large au plus étroit", () => {
    const states = organizationStates({ restrictions: { suspended: true, measures: ["PROFILE_EDIT_BLOCK", "FULL_SUSPENSION", "PUBLICATION_BLOCK", "PUBLIC_VISIBILITY_HIDDEN"] } });
    expect(states.targetedMeasures).toEqual(["PUBLIC_VISIBILITY_HIDDEN", "PUBLICATION_BLOCK", "PROFILE_EDIT_BLOCK"]);
    expect(orderedMeasures({ measures: ["PROFILE_EDIT_BLOCK", "FULL_SUSPENSION"] })[0]).toBe("FULL_SUSPENSION");
    expect(orderedMeasures(undefined)).toEqual([]);
  });
});

describe("badges d'état (un par axe)", () => {
  it("cycle de vie, puis suspension, puis restriction ciblée", () => {
    const states = organizationStates({ lifecycle_status: "CLOSING", restrictions: { suspended: true, measures: ["FULL_SUSPENSION", "CONTACT_BLOCK"] } });
    expect(organizationBadgeKinds(states)).toEqual(["CLOSING", "SUSPENDED", "RESTRICTED"]);
    expect(organizationBadgeKinds(states, { includeRestricted: false })).toEqual(["CLOSING", "SUSPENDED"]);
  });

  it("organisation inactive : badge « DORMANT » ; active sans restriction : aucun", () => {
    expect(organizationBadgeKinds(organizationStates({ lifecycle_status: "DORMANT" }))).toEqual(["DORMANT"]);
    expect(organizationBadgeKinds(organizationStates({ lifecycle_status: "ACTIVE" }))).toEqual([]);
  });
});

describe("utilitaires", () => {
  it("capacité restreinte (QD-1) et date d'effet dépassée", () => {
    expect(isCapabilityRestricted({ restricted_capabilities: ["offer.publish"] }, "offer.publish")).toBe(true);
    expect(isCapabilityRestricted({}, "offer.publish")).toBe(false);
    const now = Date.parse("2026-12-07T00:00:00Z");
    expect(isPastDate("2026-12-06T00:00:00Z", now)).toBe(true);
    expect(isPastDate("2026-12-08T00:00:00Z", now)).toBe(false);
    expect(isPastDate(null, now)).toBe(false);
  });
});

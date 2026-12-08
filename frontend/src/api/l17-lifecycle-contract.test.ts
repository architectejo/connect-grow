import { describe, expect, it } from "vitest";
import "@/i18n";
import type { ContextsResponse, OrganizationInternal, OrganizationRestriction } from "@/api/types";
import { parseContexts } from "@/hooks/use-contexts";
import { organizationStates } from "@/lib/organization-state";
import fixture from "./__fixtures__/organization-lifecycle.json";

/**
 * Contrat L1-17 (docs/specs/L1-17-contrat-api.md §0 à §3) : formes des réponses, clés exactes, absence de toute donnée interdite.
 * Fixture écrite d'après le contrat (non enregistrée auprès du backend).
 */
type Row = Record<string, unknown>;
const keys = (row: object) => Object.keys(row).sort();

const UNAVAILABLE_KEYS = ["capabilities", "id", "lifecycle_origin", "lifecycle_status", "migrated_from_business", "name", "org_type", "photo", "restrictions", "role", "status", "type"];
const RESTRICTION_KEYS = ["appeal", "category", "communicated_reason", "disclosure", "ends_at", "explanation", "id", "lifted_at", "measure", "required_action", "scope", "since", "status"];
const FORBIDDEN = ["internal_note", "imposed_by", "lifted_by", "source_type", "source_id", "lift_reason", "author", "created_by"];

describe("contexts/ (§1.2)", () => {
  const body = fixture.contexts as unknown as ContextsResponse;

  it("chaque élément de `unavailable` a exactement 12 clés, sans `restricted_capabilities` ni `closure_effective_at`", () => {
    expect(body.unavailable).toHaveLength(3);
    for (const row of body.unavailable as unknown as Row[]) {
      expect(keys(row)).toEqual(UNAVAILABLE_KEYS);
      expect(row).not.toHaveProperty("restricted_capabilities");
      expect(row).not.toHaveProperty("closure_effective_at");
      expect(row).not.toHaveProperty("governance");
    }
  });

  it("`capabilities` et `restricted_capabilities` sont disjointes ; le cycle de vie est lu sans le champ `status`", () => {
    const org = body.results.find((item) => item.type === "ORGANIZATION")!;
    expect(org.capabilities.filter((cap) => org.restricted_capabilities?.includes(cap))).toEqual([]);
    const states = organizationStates(org);
    expect(states).toMatchObject({ lifecycle: "DORMANT", suspended: false, targetedMeasures: ["PUBLICATION_BLOCK", "PROFILE_EDIT_BLOCK"] });
  });

  it("le parseur du front garde les trois états de `unavailable` et normalise les champs absents", () => {
    const data = parseContexts(body);
    expect(data.unavailable.map((org) => organizationStates(org).lifecycle)).toEqual(["CLOSING", "ARCHIVED", "ACTIVE"]);
    expect(data.unavailable.map((org) => organizationStates(org).suspended)).toEqual([false, true, true]);
    const legacy = parseContexts({ count: 1, next: null, previous: null, results: [{ type: "ORGANIZATION", id: "x", name: "x", role: "OWNER", org_type: "ONG", photo: null, capabilities: [], migrated_from_business: false }], unavailable: [] });
    expect(legacy.results[0]).toMatchObject({ lifecycle_status: "ACTIVE", restrictions: { suspended: false, measures: [] }, restricted_capabilities: [] });
  });

  it("l'origine du cycle de vie n'est servie qu'aux détenteurs de `org.view_restrictions`", () => {
    for (const row of body.unavailable) {
      if (row.lifecycle_origin !== null) expect(row.capabilities).toContain("org.view_restrictions");
    }
  });
});

describe("internal/ (§1.1)", () => {
  const org = fixture.internal_dormant as unknown as OrganizationInternal;
  it("expose lifecycle, restrictions, restricted_capabilities et name_locked ; capacités de reprise et de lecture des restrictions", () => {
    expect(org.lifecycle).toMatchObject({ status: "DORMANT", closure_effective_at: null });
    expect(org.restrictions?.measures).toEqual(["PUBLICATION_BLOCK"]);
    expect(org.restricted_capabilities).toEqual(["offer.edit", "offer.publish"]);
    expect(org.capabilities).toEqual(expect.arrayContaining(["org.confirm_activity", "org.view_restrictions"]));
    expect(typeof org.name_locked).toBe("boolean");
  });
});

describe("restrictions/ (§2.1)", () => {
  const page = fixture.restrictions as unknown as { results: OrganizationRestriction[] };
  it("ensemble de clés exact, jamais de note interne, d'auteur ni d'origine", () => {
    for (const row of page.results) {
      expect(keys(row)).toEqual(RESTRICTION_KEYS);
      for (const key of FORBIDDEN) expect(row).not.toHaveProperty(key);
    }
    expect(JSON.stringify(page)).not.toMatch(/internal_note|imposed_by|lifted_by|source_/);
  });

  it("divulgation limitée : `communicated_reason` vaut null, catégorie et action restent servies", () => {
    const limited = page.results.find((row) => row.disclosure === "LIMITED")!;
    expect(limited.communicated_reason).toBeNull();
    expect(limited.category.label).not.toBe("");
    expect(limited.required_action.code).toBe("AWAIT_REVIEW");
  });
});

describe("closure/ (§3)", () => {
  it("réponses : cycle de vie, date d'effet seulement en CLOSING, codes d'obligations seulement", () => {
    const closing = fixture.closure_closing as Row;
    const archived = fixture.closure_archived as Row;
    expect(keys(closing)).toEqual(["closure_effective_at", "lifecycle_status", "organization_id", "pending_obligations"]);
    expect(closing.closure_effective_at).not.toBeNull();
    expect(archived.closure_effective_at).toBeNull();
    for (const code of closing.pending_obligations as string[]) expect(code).toMatch(/^[a-z_]+$/);
  });
});

import { describe, expect, it } from "vitest";
import fixture from "@/api/__fixtures__/contexts.json";
import type { ContextsResponse } from "@/api/types";
import { parseContexts } from "./use-contexts";

const response = fixture.response as unknown as ContextsResponse;

describe("parseContexts (contrat de contexts/)", () => {
  it("garde results et unavailable, avec leur cycle de vie et leurs restrictions (le champ `status` n'est pas lu)", () => {
    const data = parseContexts(response);
    expect(data.results).toHaveLength(4);
    expect(data.results.filter((c) => c.type === "ORGANIZATION").every((c) => c.lifecycle_status === "ACTIVE")).toBe(true);
    expect(data.unavailable.map((o) => [o.lifecycle_status, o.restrictions.suspended, o.role])).toEqual([
      ["ACTIVE", true, "OWNER"],
      ["ARCHIVED", false, "EDITOR"],
    ]);
  });

  it("unavailable absent ou vide : liste vide", () => {
    const { unavailable: _omit, ...withoutKey } = response;
    expect(parseContexts(withoutKey).unavailable).toEqual([]);
    expect(parseContexts({ ...response, unavailable: [] }).unavailable).toEqual([]);
  });

  it("cycle de vie et restrictions absents : ACTIVE, sans mesure ; ancien format (tableau) toléré", () => {
    const legacy = response.results.map(({ status: _status, lifecycle_status: _l, restrictions: _r, restricted_capabilities: _c, ...rest }) => rest) as unknown as ContextsResponse["results"];
    const orgs = parseContexts(legacy).results.filter((c) => c.type === "ORGANIZATION");
    expect(orgs.every((c) => c.lifecycle_status === "ACTIVE" && c.restrictions?.suspended === false && c.restrictions.measures.length === 0)).toBe(true);
    expect(parseContexts(legacy).unavailable).toEqual([]);
  });

  it("ignore une entrée de `unavailable` qui ne serait pas une organisation", () => {
    const odd = { ...response, unavailable: [{ ...response.results[0] }] } as unknown as ContextsResponse;
    expect(parseContexts(odd).unavailable).toEqual([]);
  });

  it("une organisation ni suspendue ni archivée mais en fermeture (CLOSING) est gardée", () => {
    const closing = { ...response, unavailable: [{ ...response.unavailable![0], lifecycle_status: "CLOSING", restrictions: { suspended: false, measures: [] } }] } as unknown as ContextsResponse;
    expect(parseContexts(closing).unavailable.map((o) => o.lifecycle_status)).toEqual(["CLOSING"]);
  });

  it("aucun champ sensible dans le contrat : ni motif, ni date, ni auteur, ni NIF, ni membres (12 clés)", () => {
    const keys = Object.keys(response.unavailable?.[0] ?? {}).sort();
    expect(keys).toEqual(["capabilities", "id", "lifecycle_origin", "lifecycle_status", "migrated_from_business", "name", "org_type", "photo", "restrictions", "role", "status", "type"]);
  });
});

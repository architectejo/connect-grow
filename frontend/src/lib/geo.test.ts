import { describe, expect, it } from "vitest";
import "@/i18n";
import type { City } from "@/api/types";
import { formatDistanceKm, formatNear, geoErrorKind, provenanceRows } from "./geo";

const err = (status: number, code: string) => ({ isAxiosError: true, response: { status, data: { code } } });

describe("geo", () => {
  it("reconnaît les erreurs du contrat", () => {
    expect(geoErrorKind(err(403, "geo_consent_required"))).toBe("consent_required");
    expect(geoErrorKind(err(400, "near_required"))).toBe("near_required");
    expect(geoErrorKind(err(400, "invalid_radius"))).toBe("invalid_radius");
    expect(geoErrorKind(err(403, "DENY_PERMISSION"))).toBeNull();
    expect(geoErrorKind(err(500, "near_required"))).toBeNull();
  });

  it("formate near et la distance", () => {
    expect(formatNear(-4.325123, 15.3222)).toBe("-4.3251,15.3222");
    expect(formatDistanceKm(2.5)).toBe("2,5 km");
    expect(formatDistanceKm(0)).toBe("moins de 500 m");
  });

  it("résout les zones avec le catalogue et ne liste que ce que le serveur renvoie", () => {
    const cities = [{ id: "c1", name: "Kinshasa", communes: [{ id: "m1", name: "Gombe" }] }] as unknown as City[];
    const rows = provenanceRows(
      { min_count: 10, communes: [{ commune_id: "m1", count: 14 }, { commune_id: "zz", count: 20 }], cities: [{ city_id: "c1", count: 22 }], hidden_zones: 3 },
      cities,
    );
    expect(rows.communes.map((r) => r.label)).toEqual(["Zone inconnue", "Gombe (Kinshasa)"]);
    expect(rows.cities[0].label).toBe("Kinshasa");
    expect(rows.hidden).toBe(3);
  });
});

import { describe, expect, it } from "vitest";
import { isUuid, organizationFromSearch } from "./organization-filter";

describe("organization-filter", () => {
  it("reconnaît un UUID", () => {
    expect(isUuid("3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e")).toBe(true);
    expect(isUuid("abc")).toBe(false);
    expect(isUuid("")).toBe(false);
    expect(isUuid(null)).toBe(false);
  });
  it("lit organization puis l'alias organization_id", () => {
    expect(organizationFromSearch(new URLSearchParams("organization=a"))).toBe("a");
    expect(organizationFromSearch(new URLSearchParams("organization_id=b"))).toBe("b");
    expect(organizationFromSearch(new URLSearchParams("organization=a&organization_id=b"))).toBe("a");
    expect(organizationFromSearch(new URLSearchParams(""))).toBe("");
  });
});

import { describe, expect, it } from "vitest";
import { expiryState } from "./verification-expiry";

const NOW = new Date("2026-12-08T10:00:00Z");

describe("expiryState", () => {
  it("sans date : n'expire pas", () => {
    expect(expiryState(null, NOW)).toBe("none");
    expect(expiryState(undefined, NOW)).toBe("none");
    expect(expiryState("pas une date", NOW)).toBe("none");
  });
  it("valide, bientôt, expiré", () => {
    expect(expiryState("2027-06-01T00:00:00Z", NOW)).toBe("valid");
    expect(expiryState("2026-12-30T00:00:00Z", NOW)).toBe("soon");
    expect(expiryState("2026-12-08T09:00:00Z", NOW)).toBe("expired");
  });
});

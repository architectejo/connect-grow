import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import "@/i18n";
import type { VerifiedClaim } from "@/api/types";
import { VerifiedClaims } from "./VerifiedClaims";

const rccm: VerifiedClaim = { code: "RCCM_VERIFIED", label: "x", verified_at: "2026-09-12T10:00:00Z", expires_at: null };

describe("VerifiedClaims : lisibilité mobile (règle 3)", () => {
  it("forme compacte : le libellé complet n'est jamais rogné (pas de nowrap)", () => {
    render(<VerifiedClaims claims={[rccm]} compact />);
    const item = screen.getByRole("listitem");
    expect(item).toHaveTextContent("Existence juridique vérifiée (RCCM)");
    expect(item.className).not.toContain("whitespace-nowrap");
  });

  it("forme complète : les dates sont sur une seconde ligne", () => {
    render(<VerifiedClaims claims={[rccm]} />);
    const dates = screen.getByTestId("claim-dates");
    expect(dates).toHaveTextContent(/12 septembre 2026/);
    expect(dates.className).toContain("basis-full");
  });
});

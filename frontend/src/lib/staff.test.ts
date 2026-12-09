import { describe, expect, it } from "vitest";
import type { User } from "@/api/types";
import { backofficeHome, canExportFinance, canSeeFeatures, canSeeFinance, canUseBackoffice } from "./staff";

const user = (staff: User["staff"]): Pick<User, "staff"> => ({ staff });
const staff = (features: boolean, finance: boolean, finance_export: boolean, is_staff = true) => user({ is_staff, backoffice: { features, finance, finance_export } });

describe("droits du personnel (affichage)", () => {
  it("tout est refusé sans profil, sans bloc staff ou hors personnel", () => {
    for (const u of [null, undefined, {}, staff(true, true, true, false), staff(false, false, false)]) {
      expect(canUseBackoffice(u)).toBe(false);
      expect(canSeeFinance(u)).toBe(false);
      expect(canExportFinance(u)).toBe(false);
      expect(backofficeHome(u)).toBeNull();
    }
  });
  it("suit chaque droit", () => {
    expect(canSeeFeatures(staff(true, false, false))).toBe(true);
    expect(canSeeFinance(staff(true, false, false))).toBe(false);
    expect(canUseBackoffice(staff(false, true, false))).toBe(true);
    expect(canExportFinance(staff(false, true, false))).toBe(false);
    expect(canExportFinance(staff(false, true, true))).toBe(true);
    expect(backofficeHome(staff(false, true, false))).toBe("/admin/finance");
    expect(backofficeHome(staff(true, true, true))).toBe("/admin/features");
  });
});

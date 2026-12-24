import { afterEach, describe, expect, it, vi } from "vitest";
import apiClient from "@/api/client";
import "@/i18n";
import { describeApiError } from "@/lib/api-errors";
import { defaultFinanceRange, downloadFinanceCsv, isFeatureDisabled, isStepUpRequired, isValidOtpCode, stepUpErrorKey, validateFinanceRange } from "./backoffice";

const err = (status: number, code: string) => ({ isAxiosError: true, response: { status, data: { code, detail: "x" }, headers: {} } });

describe("lib/backoffice", () => {
  afterEach(() => vi.restoreAllMocks());

  it("l'export finance accepte aussi le JSON : `text/csv` seul est refusé en 406 par le serveur", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValue(err(403, "second_factor_required"));
    const error = await downloadFinanceCsv("payments", "2026-12-01", "2026-12-02").catch((e: unknown) => e);
    expect(get).toHaveBeenCalledWith("backoffice/finance/export/", {
      params: { kind: "payments", from: "2026-12-01", to: "2026-12-02" },
      responseType: "blob",
      headers: { Accept: "text/csv, application/json" },
    });
    expect(isStepUpRequired(error)).toBe(true);
  });
  it("reconnaît le step-up requis et la fonctionnalité coupée", () => {
    expect(isStepUpRequired(err(403, "second_factor_required"))).toBe(true);
    expect(isStepUpRequired(err(403, "DENY_PERMISSION"))).toBe(false);
    expect(isFeatureDisabled(err(403, "feature_disabled"))).toBe(true);
  });
  it("affiche un message français pour feature_disabled", () => {
    expect(describeApiError(err(403, "feature_disabled"))).toBe("Cette fonctionnalité est temporairement désactivée.");
  });
  it("associe les erreurs de step-up à des clés", () => {
    expect(stepUpErrorKey(err(409, "no_phone"))).toBe("backoffice.stepUp.errors.no_phone");
    expect(stepUpErrorKey(err(429, "otp_too_soon"))).toBe("backoffice.stepUp.errors.otp_too_soon");
    expect(stepUpErrorKey(err(400, "otp_expired"))).toBe("backoffice.stepUp.errors.otp_expired");
    expect(stepUpErrorKey(err(500, "x"))).toBe("backoffice.stepUp.errors.generic");
  });
  it("valide le code et la période", () => {
    expect(isValidOtpCode("123456")).toBe(true);
    expect(isValidOtpCode("12a")).toBe(false);
    expect(validateFinanceRange("2026-01-01", "2026-01-31")).toBeNull();
    expect(validateFinanceRange("2026-02-01", "2026-01-31")).toBe("order");
    expect(validateFinanceRange("2025-01-01", "2026-12-31")).toBe("tooLong");
    expect(validateFinanceRange("", "2026-01-01")).toBe("invalid");
    const r = defaultFinanceRange(new Date(2026, 11, 8));
    expect(r).toEqual({ from: "2026-11-08", to: "2026-12-08" });
  });
});

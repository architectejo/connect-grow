import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { PromotionStatusBadge } from "./Status";

describe("PromotionStatusBadge", () => {
  it("peut figurer dans un paragraphe sans élément bloc (validateDOMNesting)", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const { container } = render(
      <p>
        Cible <PromotionStatusBadge status="ACTIVE" />
      </p>,
    );
    expect(container.querySelector("p div")).toBeNull();
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });
});

describe("libellés i18n (QA)", () => {
  it("statuts de finance : tous les statuts de paiement et de remboursement sont traduits, repli lisible sinon", () => {
    for (const s of ["INITIATED", "PENDING", "SUCCESSFUL", "FAILED", "EXPIRED", "CANCELLED", "RECONCILIATION_REQUIRED", "REQUESTED", "APPROVED", "SUBMITTED", "REFUNDED", "REJECTED"]) {
      expect(i18n.exists(`backoffice.finance.status.${s}`), s).toBe(true);
    }
    expect(i18n.t("backoffice.finance.status.unknown", { status: "X_NEW" })).toBe("Statut inconnu (X_NEW)");
  });

  it("offres les plus vues : accord au singulier", () => {
    expect(i18n.t("statsPage.topOffers.contacts", { count: 1, formatted: "1" })).toBe("1 contact");
    expect(i18n.t("statsPage.topOffers.contacts", { count: 6, formatted: "6" })).toBe("6 contacts");
    expect(i18n.t("statsPage.topOffers.views", { count: 29, formatted: "29" })).toBe("29 vues");
  });
});

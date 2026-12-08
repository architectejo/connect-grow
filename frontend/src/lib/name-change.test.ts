import { describe, expect, it } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import i18n from "@/i18n";
import type { NameChangeRequest } from "@/api/types";
import {
  buildNameChangeBody,
  classifyNameChangeError,
  findOpenRequest,
  initialValues,
  isNameLocked,
  proofTypesFor,
  validateNameChange,
  type NameChangeValues,
} from "./name-change";

const t = i18n.t.bind(i18n);
const current = { name: "Atelier X", legalName: "Atelier X SARL" };
const limits = { name_min_length: 2, name_max_length: 50 };
const err = (status: number, data: Record<string, unknown>) => ({ response: { status, data, headers: {} } });
const values = (patch: Partial<NameChangeValues>): NameChangeValues => ({ ...initialValues("", current), ...patch });

describe("demande de modification du nom : logique", () => {
  it("correction : champs préremplis, motif imposé, seuls les champs modifiés sont envoyés", () => {
    const v = initialValues("TYPO_CORRECTION", current);
    expect(v).toMatchObject({ displayName: "Atelier X", legalName: "Atelier X SARL", reason: "typo" });
    const body = buildNameChangeBody({ ...v, displayName: " Atelier  X " }, current, "pw");
    expect(body).toEqual({
      change_type: "TYPO_CORRECTION",
      proposed_display_name: "Atelier  X",
      proposed_legal_name: "",
      reason_code: "typo",
      note: "",
      confirm: true,
      password: "pw",
    });
  });

  it("rien à changer : détecté localement", () => {
    expect(validateNameChange(initialValues("TYPO_CORRECTION", current), current, limits, t).nothing).toBe(true);
    expect(validateNameChange(values({ type: "DISPLAY_NAME_CHANGE", displayName: "Atelier X", reason: "other" }), current, limits, t).nothing).toBe(true);
  });

  it("type, nom et motif obligatoires ; longueurs lues dans limits", () => {
    expect(validateNameChange(values({}), current, limits, t).type).toBe(fr.nameChange.err.typeRequired);
    const e = validateNameChange(values({ type: "DISPLAY_NAME_CHANGE" }), current, limits, t);
    expect(e.displayName).toBe(fr.nameChange.err.displayRequired);
    expect(e.reason).toBe(fr.nameChange.err.reasonRequired);
    expect(validateNameChange(values({ type: "DISPLAY_NAME_CHANGE", displayName: "A".repeat(51), reason: "other" }), current, limits, t).displayName).toBeTruthy();
    expect(validateNameChange(values({ type: "LEGAL_NAME_CHANGE", legalName: "", reason: "legal_rename" }), current, limits, t).legalName).toBe(fr.nameChange.err.legalRequired);
    expect(validateNameChange(values({ type: "DISPLAY_NAME_CHANGE", displayName: "Nouveau", reason: "other", note: "x".repeat(501) }), current, limits, t).note).toBeTruthy();
  });

  it("dénomination légale : le nom affiché n'est envoyé qu'avec la case", () => {
    const base = values({ type: "LEGAL_NAME_CHANGE", legalName: "Atelier Y SARL", displayName: "Atelier Y", reason: "legal_rename" });
    expect(buildNameChangeBody(base, current, "p")).toMatchObject({ proposed_display_name: "", proposed_legal_name: "Atelier Y SARL" });
    expect(buildNameChangeBody({ ...base, alsoDisplay: true }, current, "p")).toMatchObject({ proposed_display_name: "Atelier Y" });
  });

  it("classe les erreurs du contrat", () => {
    expect(classifyNameChangeError(err(403, { code: "reauthentication_failed" })).kind).toBe("reauth");
    expect(classifyNameChangeError(err(400, { code: "nothing_to_change" })).kind).toBe("nothing");
    expect(classifyNameChangeError(err(409, { code: "name_change_not_required" })).kind).toBe("notRequired");
    expect(classifyNameChangeError(err(409, { code: "name_change_already_open" })).kind).toBe("alreadyOpen");
    expect(classifyNameChangeError(err(409, { code: "name_change_not_open" })).kind).toBe("notOpen");
    expect(classifyNameChangeError(err(400, { code: "not_applicable" })).kind).toBe("other");
    expect(classifyNameChangeError(err(400, { proposed_display_name: ["Nom invalide."] }))).toMatchObject({ kind: "fields", displayName: "Nom invalide." });
  });

  it("verrou, pièces proposées, demande ouverte", () => {
    const verification = { required: [{ document_type: "RCCM", label: "", state: "NONE" }] } as never;
    expect(isNameLocked({ name_locked: true, verification })).toBe(true);
    expect(isNameLocked({ name_locked: false, verification: { required: [{ state: "VALIDE" }] } as never })).toBe(false);
    expect(isNameLocked({ verification: { required: [{ state: "EN_ATTENTE" }] } as never })).toBe(true);
    expect(proofTypesFor("ENTREPRISE")).toEqual(["NAME_CHANGE_PROOF", "RCCM"]);
    expect(proofTypesFor("ONG")).toEqual(["NAME_CHANGE_PROOF", "ARRETE_ONG"]);
    expect(proofTypesFor("BOUTIQUE")).toEqual(["NAME_CHANGE_PROOF"]);
    const list = [{ id: "a", status: "CANCELLED" }, { id: "b", status: "PENDING_REVIEW" }] as NameChangeRequest[];
    expect(findOpenRequest(list)?.id).toBe("b");
  });
});

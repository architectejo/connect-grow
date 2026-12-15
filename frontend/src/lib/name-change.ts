import type { KycDocumentType, NameChangeBody, NameChangeReason, NameChangeRequest, NameChangeStatus, NameChangeType, OrganizationInternal, OrganizationLimits, OrganizationType } from "@/api/types";
import { apiErrorCode, httpStatus } from "@/lib/errors";
import { parseApiErrors } from "@/lib/validation-core";

/** Demande de modification du nom (contrat L1-17 §4, ADR 0011 §4.7). Aucune règle de décision ici : le serveur reste le juge. */

export const NAME_CHANGE_TYPES: readonly NameChangeType[] = ["TYPO_CORRECTION", "DISPLAY_NAME_CHANGE", "LEGAL_NAME_CHANGE"];

export const NOTE_MAX_LENGTH = 500;

/** Motifs proposés par type (spec L1-17 §9.4). La correction d'une faute impose `typo`, sans contrôle affiché. */
export const REASONS_BY_TYPE: Record<NameChangeType, readonly NameChangeReason[]> = {
  TYPO_CORRECTION: ["typo"],
  DISPLAY_NAME_CHANGE: ["rebranding", "other"],
  LEGAL_NAME_CHANGE: ["legal_rename", "legal_form_change", "other"],
};

/** Une demande ouverte bloque toute nouvelle demande (`409 name_change_already_open`). */
const OPEN_STATUSES: readonly NameChangeStatus[] = ["DOCUMENTS_REQUIRED", "PENDING_REVIEW"];
export const isOpenNameChange = (status: NameChangeStatus) => OPEN_STATUSES.includes(status);

/** La demande ouverte de la liste (plus récentes d'abord), ou undefined. */
export const findOpenRequest = (requests: readonly NameChangeRequest[]): NameChangeRequest | undefined => requests.find((request) => isOpenNameChange(request.status));

/**
 * Le nom est-il verrouillé ? `name_locked` du serveur fait foi ; sans lui (serveur antérieur), repli sur les pièces exigées
 * (une pièce en attente ou validée verrouille le nom, ADR 0006 §19.1).
 */
export function isNameLocked(org: Pick<OrganizationInternal, "name_locked" | "verification">): boolean {
  if (typeof org.name_locked === "boolean") return org.name_locked;
  return org.verification.required.some((doc) => doc.state === "VALIDE" || doc.state === "EN_ATTENTE");
}

/** Pièces proposables pour une demande : `NAME_CHANGE_PROOF` toujours, plus la pièce d'enregistrement du type d'organisation. */
export function proofTypesFor(orgType: OrganizationType): KycDocumentType[] {
  const types: KycDocumentType[] = ["NAME_CHANGE_PROOF"];
  if (orgType === "ENTREPRISE") types.push("RCCM");
  if (orgType === "ONG") types.push("ARRETE_ONG");
  return types;
}

export interface NameChangeValues {
  type: NameChangeType | "";
  /** Nom affiché saisi (corrigé ou nouveau selon le type). */
  displayName: string;
  /** Dénomination légale saisie (corrigée ou nouvelle selon le type). */
  legalName: string;
  /** `LEGAL_NAME_CHANGE` : changer aussi le nom affiché. */
  alsoDisplay: boolean;
  reason: NameChangeReason | "";
  note: string;
}

export type NameChangeField = "type" | "displayName" | "legalName" | "reason" | "note";
export type NameChangeFieldErrors = Partial<Record<NameChangeField, string>> & { nothing?: boolean };

/** Valeurs de départ : correction d'une faute = champs préremplis avec les noms actuels (spec §9.4.5). */
export function initialValues(type: NameChangeType | "", current: { name: string; legalName: string }): NameChangeValues {
  return {
    type,
    displayName: type === "TYPO_CORRECTION" ? current.name : "",
    legalName: type === "TYPO_CORRECTION" ? current.legalName : "",
    alsoDisplay: false,
    reason: type ? (REASONS_BY_TYPE[type].length === 1 ? REASONS_BY_TYPE[type][0] : "") : "",
    note: "",
  };
}

const same = (a: string, b: string) => a.trim() === b.trim();

/** Noms réellement proposés : un nom non modifié (ou identique au nom actuel) est une chaîne vide (spec §9.4.5). */
export function proposedNames(values: NameChangeValues, current: { name: string; legalName: string }): { display: string; legal: string } {
  const display = values.displayName.trim();
  const legal = values.legalName.trim();
  const diff = (value: string, actual: string) => (same(value, actual) ? "" : value);
  switch (values.type) {
    case "TYPO_CORRECTION":
      return { display: diff(display, current.name), legal: diff(legal, current.legalName) };
    case "DISPLAY_NAME_CHANGE":
      return { display: diff(display, current.name), legal: "" };
    case "LEGAL_NAME_CHANGE":
      return { display: values.alsoDisplay ? diff(display, current.name) : "", legal: diff(legal, current.legalName) };
    default:
      return { display: "", legal: "" };
  }
}

type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * Contrôles locaux avant envoi (le serveur contrôle à nouveau). Retourne les erreurs par champ ; `nothing` quand rien n'est à changer.
 * Longueurs lues dans `organizations/limits/` (règle 11).
 */
export function validateNameChange(
  values: NameChangeValues,
  current: { name: string; legalName: string },
  limits: Pick<OrganizationLimits, "name_min_length" | "name_max_length">,
  t: Translate,
): NameChangeFieldErrors {
  const errors: NameChangeFieldErrors = {};
  if (!values.type) {
    errors.type = t("nameChange.err.typeRequired");
    return errors;
  }
  const { display, legal } = proposedNames(values, current);
  const checkLength = (field: "displayName" | "legalName", value: string) => {
    if (value.length > 0 && value.length < limits.name_min_length) errors[field] = t("orgNew.nameRequired", { min: limits.name_min_length });
    else if (value.length > limits.name_max_length) errors[field] = t("orgNew.nameTooLong", { max: limits.name_max_length });
  };
  const rawDisplay = values.displayName.trim();
  const rawLegal = values.legalName.trim();
  if (values.type === "LEGAL_NAME_CHANGE") {
    if (!rawLegal) errors.legalName = t("nameChange.err.legalRequired");
    if (values.alsoDisplay && !rawDisplay) errors.displayName = t("nameChange.err.displayRequired");
  } else {
    // Correction ou nouveau nom affiché : le nom affiché ne peut pas être vidé ; la dénomination légale non plus si elle existe déjà
    if (!rawDisplay) errors.displayName = t("nameChange.err.displayRequired");
    if (values.type === "TYPO_CORRECTION" && !rawLegal && current.legalName.trim()) errors.legalName = t("nameChange.err.legalRequired");
  }
  checkLength("displayName", display);
  checkLength("legalName", legal);
  if (!values.reason) errors.reason = t("nameChange.err.reasonRequired");
  if (values.note.length > NOTE_MAX_LENGTH) errors.note = t("nameChange.err.noteTooLong", { max: NOTE_MAX_LENGTH });
  // Rien à changer : seulement si aucun autre message de nom n'est déjà affiché
  if (!errors.displayName && !errors.legalName && !display && !legal) errors.nothing = true;
  return errors;
}

/** Corps de `POST name-change-requests/`. Le mot de passe n'est conservé nulle part ailleurs que dans cet objet transitoire. */
export function buildNameChangeBody(values: NameChangeValues, current: { name: string; legalName: string }, password: string): NameChangeBody {
  if (!values.type || !values.reason) throw new Error("incomplete name change values");
  const { display, legal } = proposedNames(values, current);
  return {
    change_type: values.type,
    proposed_display_name: display,
    proposed_legal_name: legal,
    reason_code: values.reason,
    note: values.note.trim(),
    confirm: true,
    password,
  };
}

/** Échec d'un envoi, réduit à ce que l'interface sait traiter (spec §9.5). */
export type NameChangeFailure =
  | { kind: "fields"; displayName?: string; legalName?: string; confirm?: string; general?: string }
  | { kind: "nothing" }
  | { kind: "reauth" }
  | { kind: "notRequired" }
  | { kind: "alreadyOpen" }
  | { kind: "notOpen" }
  | { kind: "other" };

export function classifyNameChangeError(error: unknown): NameChangeFailure {
  const code = apiErrorCode(error);
  const status = httpStatus(error);
  if (code === "reauthentication_failed") return { kind: "reauth" };
  if (code === "nothing_to_change") return { kind: "nothing" };
  if (code === "name_change_not_required") return { kind: "notRequired" };
  if (code === "name_change_already_open") return { kind: "alreadyOpen" };
  if (code === "name_change_not_open" || code === "name_change_request_not_found") return { kind: "notOpen" };
  if (status === 400 && (!code || code === "invalid_name")) {
    const { fields, general } = parseApiErrors(error);
    if (fields.proposed_display_name || fields.proposed_legal_name || fields.confirm || fields.change_type || fields.reason_code || general) {
      return { kind: "fields", displayName: fields.proposed_display_name, legalName: fields.proposed_legal_name, confirm: fields.confirm, general: general ?? fields.change_type ?? fields.reason_code };
    }
  }
  return { kind: "other" };
}

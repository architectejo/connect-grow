import apiClient from "@/api/client";
import type { FinanceExportKind } from "@/api/types";
import { apiErrorCode, blobText, httpStatus } from "@/lib/errors";

/** Codes de la seconde authentification (contrat L1-15). */
export const STEP_UP_REQUIRED = "second_factor_required";

/** Action sensible refusée hors fenêtre de seconde authentification. */
export const isStepUpRequired = (error: unknown) => httpStatus(error) === 403 && apiErrorCode(error) === STEP_UP_REQUIRED;

/** Fonctionnalité coupée par le back-office (403 `feature_disabled`). */
export const isFeatureDisabled = (error: unknown) => httpStatus(error) === 403 && apiErrorCode(error) === "feature_disabled";

/** Clé i18n du message d'une erreur de seconde authentification. */
export function stepUpErrorKey(error: unknown): string {
  const code = apiErrorCode(error);
  switch (code) {
    case "no_phone":
    case "otp_too_soon":
    case "otp_invalid":
    case "otp_expired":
    case "otp_attempts_exceeded":
      return `backoffice.stepUp.errors.${code}`;
    default:
      return httpStatus(error) === 429 ? "backoffice.stepUp.errors.otp_too_soon" : "backoffice.stepUp.errors.generic";
  }
}

export const isValidOtpCode = (code: string) => /^\d{4,8}$/.test(code.trim());

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const toIso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Période par défaut : les 30 derniers jours. */
export function defaultFinanceRange(now: Date = new Date()) {
  const from = new Date(now);
  from.setDate(from.getDate() - 30);
  return { from: toIso(from), to: toIso(now) };
}

/** Période valide : dates AAAA-MM-JJ, début avant fin, 366 jours au plus. */
export function validateFinanceRange(from: string, to: string): "invalid" | "order" | "tooLong" | null {
  if (!DAY.test(from) || !DAY.test(to)) return "invalid";
  const a = Date.parse(from);
  const b = Date.parse(to);
  if (Number.isNaN(a) || Number.isNaN(b)) return "invalid";
  if (a > b) return "order";
  return (b - a) / 86_400_000 > 366 ? "tooLong" : null;
}

/** Lit le corps JSON d'une erreur reçue en blob (téléchargement) pour que `code` reste lisible. */
async function unwrapBlobError(error: unknown): Promise<unknown> {
  const response = (error as { response?: { data?: unknown } }).response;
  if (response?.data instanceof Blob) {
    try {
      response.data = JSON.parse(await blobText(response.data));
    } catch {
      response.data = {};
    }
  }
  return error;
}

/** Export CSV de la finance (droit + seconde authentification) ; ne garde rien en mémoire après le téléchargement.
 * `application/json` est obligatoire dans `Accept` : DRF n'a pas de rendu CSV et répondrait 406 avant la vue. */
export async function downloadFinanceCsv(kind: FinanceExportKind, from: string, to: string): Promise<void> {
  let blob: Blob;
  try {
    const response = await apiClient.get<Blob>("backoffice/finance/export/", { params: { kind, from, to }, responseType: "blob", headers: { Accept: "text/csv, application/json" } });
    blob = response.data instanceof Blob ? response.data : new Blob([response.data as BlobPart], { type: "text/csv" });
  } catch (error) {
    throw await unwrapBlobError(error);
  }
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = `finance-${kind}-${from}-${to}.csv`;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

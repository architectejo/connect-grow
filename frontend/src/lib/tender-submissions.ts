import type { TFunction } from "i18next";
import type { Currency } from "@/api/types";
import { apiErrorCode, httpStatus } from "@/lib/errors";
import { formatPrice } from "@/lib/format";
import { downloadErrorMessage } from "@/lib/recruitment";

// Soumissions d'appel d'offres illisibles (ECA-02, ADR 0013). Le serveur dit seulement QUE le contenu chiffré ne peut
// pas être lu, jamais pourquoi : le front n'invente aucune cause (clé, données altérées…).

/** Code du 503 renvoyé au téléchargement du document d'une soumission illisible. */
export const SUBMISSION_UNREADABLE = "submission_unreadable";

/** Vrai si le serveur signale le contenu illisible. Champ absent (serveur antérieur à ECA-02) : soumission lisible. */
export const isUnreadable = (submission: { unreadable?: boolean | null }): boolean => submission.unreadable === true;

/** Montant d'une soumission lisible ; « — » s'il manque (jamais « NaN » ni « undefined »). */
export function submissionPrice(submission: { amount: string | null; currency: Currency | null }): string {
  if (!submission.amount || !submission.currency) return "—";
  return formatPrice(submission.amount, submission.currency);
}

/** Un corps d'erreur `{detail, code}` tient en quelques centaines d'octets : au-delà, il n'est pas lu. */
const MAX_ERROR_BODY_BYTES = 4096;

function blobText(blob: Blob): Promise<string> {
  if (typeof blob.text === "function") return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

/**
 * Code `{code}` d'une erreur de téléchargement. Le téléchargement demande un blob (`responseType: "blob"`) : le corps
 * d'erreur JSON arrive alors sous forme de Blob et se lit à part. Seul le corps d'une ERREUR est lu, jamais un document.
 * Corps absent, trop long ou non JSON : undefined.
 */
export async function downloadErrorCode(error: unknown): Promise<string | undefined> {
  const direct = apiErrorCode(error);
  if (direct) return direct;
  const data = (error as { response?: { data?: unknown } } | null)?.response?.data;
  if (typeof Blob === "undefined" || !(data instanceof Blob) || data.size === 0 || data.size > MAX_ERROR_BODY_BYTES) return undefined;
  try {
    const body: unknown = JSON.parse(await blobText(data));
    const code = (body as { code?: unknown } | null)?.code;
    return typeof code === "string" ? code : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Message d'échec du téléchargement d'un document de soumission. Le 503 `submission_unreadable` a son texte dédié ;
 * les autres cas (403, 404, 429, réseau, autre 5xx) gardent le texte commun des fichiers privés.
 */
export async function submissionDownloadErrorMessage(t: TFunction, error: unknown): Promise<string> {
  if (httpStatus(error) === 503 && (await downloadErrorCode(error)) === SUBMISSION_UNREADABLE) return t("tenders.unreadable.downloadError");
  return downloadErrorMessage(t, error);
}

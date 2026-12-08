import type { TFunction } from "i18next";
import { apiErrorCode, apiErrorMessage, httpStatus } from "@/lib/errors";

/** Identifiant de page : lettres, chiffres, `_.-`, 64 caractères au plus (contrat L2-10). */
export const PAGE_ID_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/;

export interface SocialDraft {
  pageId: string;
  pageName: string;
  token: string;
}

export function validateSocialDraft(draft: SocialDraft): Partial<Record<keyof SocialDraft, string>> {
  const errors: Partial<Record<keyof SocialDraft, string>> = {};
  if (!PAGE_ID_PATTERN.test(draft.pageId.trim())) errors.pageId = "social.errors.pageId";
  if (!draft.pageName.trim()) errors.pageName = "social.errors.pageName";
  const len = draft.token.trim().length;
  if (len < 10 || len > 1000) errors.token = "social.errors.token";
  return errors;
}

/** Message lisible pour une erreur de l'API sociale (403, 404, 409, 400). */
export function socialErrorMessage(t: TFunction, error: unknown): string {
  const status = httpStatus(error);
  const code = apiErrorCode(error);
  if (status === 403) return t("social.errors.forbidden");
  if (status === 409 && code === "post_not_retryable") return t("social.errors.notRetryable");
  if (status === 409 && code === "page_disconnected") return t("social.errors.pageDisconnected");
  if (status === 404) return t("social.errors.notFound");
  if (status === 409) return t("social.errors.conflict");
  return apiErrorMessage(error, t("social.errors.generic"));
}

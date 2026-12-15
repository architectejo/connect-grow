import i18n from "@/i18n";
import { describeApiError } from "@/lib/api-errors";
import { apiErrorCode, httpStatus } from "@/lib/errors";

/** Message français d'une erreur du support : codes métier, puis 404, puis message générique. */
export function supportErrorMessage(error: unknown): string {
  const code = apiErrorCode(error);
  const status = httpStatus(error);
  if (code === "support_too_many_open") return i18n.t("support.errors.tooManyOpen");
  if (code === "support_ticket_closed") return i18n.t("support.errors.closed");
  if (code === "support_too_many_messages") return i18n.t("support.errors.tooManyMessages");
  if (status === 404) return i18n.t("support.errors.notFound");
  return describeApiError(error);
}

const GUEST_PREFIX = "support-guest-token:";

/** Le code de suivi d'un visiteur reste en mémoire de l'onglet seulement (jamais dans l'URL). */
export const guestToken = {
  get: (id: string) => (typeof sessionStorage === "undefined" ? null : sessionStorage.getItem(GUEST_PREFIX + id)),
  set: (id: string, token: string) => typeof sessionStorage !== "undefined" && sessionStorage.setItem(GUEST_PREFIX + id, token),
  /** Purge tous les codes de suivi invité de l'onglet (fin de session : poste partagé). */
  clearAll: () => {
    if (typeof sessionStorage === "undefined") return;
    Object.keys(sessionStorage)
      .filter((key) => key.startsWith(GUEST_PREFIX))
      .forEach((key) => sessionStorage.removeItem(key));
  },
};

/** Validation du formulaire de contact (clés i18n d'erreur par champ). */
export function validateTicketForm(
  values: { email: string; category: string; subject: string; body: string },
  options: { guest: boolean; maxLength: number },
): Record<string, string> {
  const errors: Record<string, string> = {};
  if (options.guest && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(values.email.trim())) errors.email = "support.validation.email";
  if (!values.category) errors.category = "support.validation.category";
  if (!values.subject.trim()) errors.subject = "support.validation.subject";
  if (!values.body.trim()) errors.body = "support.validation.body";
  else if (values.body.length > options.maxLength) errors.body = "support.validation.bodyTooLong";
  return errors;
}

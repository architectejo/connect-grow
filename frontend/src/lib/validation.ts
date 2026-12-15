import { z } from "zod";
import i18n from "@/i18n";
import { PASSWORD_MIN } from "./validation-core";

// Schémas zod : réservés aux pages à formulaire (chargées à la demande). Les utilitaires sans zod sont dans validation-core.
export * from "./validation-core";

export const localPhoneSchema = z
  .string()
  .min(1, i18n.t("validation.phoneRequired"))
  .regex(/^\d{9}$/, i18n.t("validation.phoneFormat"));

export const emailSchema = z.string().trim().min(1, i18n.t("validation.emailRequired")).email(i18n.t("validation.emailInvalid"));

export const passwordSchema = z
  .string()
  .min(PASSWORD_MIN, i18n.t("validation.passwordMin", { min: PASSWORD_MIN }))
  .regex(/[A-Za-z]/, i18n.t("validation.passwordLetter"))
  .regex(/\d/, i18n.t("validation.passwordDigit"));

export const otpSchema = z.string().regex(/^\d{6}$/, i18n.t("validation.otpFormat"));

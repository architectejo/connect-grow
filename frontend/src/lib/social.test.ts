import { describe, expect, it } from "vitest";
import { socialErrorMessage, validateSocialDraft } from "./social";
import "@/i18n";
import i18n from "@/i18n";

const err = (status: number, data: unknown) => Object.assign(new Error("x"), { response: { status, data } });

describe("validateSocialDraft", () => {
  it("accepte une saisie valide", () => {
    expect(validateSocialDraft({ pageId: "123_a-b.c", pageName: "Atelier", token: "EAAB1234567890" })).toEqual({});
  });
  it("refuse identifiant, nom et jeton invalides", () => {
    const e = validateSocialDraft({ pageId: "a b", pageName: " ", token: "court" });
    expect(Object.keys(e).sort()).toEqual(["pageId", "pageName", "token"]);
  });
  it("refuse un jeton de plus de 1000 caractères", () => {
    expect(validateSocialDraft({ pageId: "1", pageName: "n", token: "x".repeat(1001) }).token).toBeDefined();
  });
});

describe("socialErrorMessage", () => {
  const t = i18n.t.bind(i18n);
  it("distingue les 409 du contrat", () => {
    expect(socialErrorMessage(t, err(409, { code: "post_not_retryable" }))).toBe(t("social.errors.notRetryable"));
    expect(socialErrorMessage(t, err(409, { code: "page_disconnected" }))).toBe(t("social.errors.pageDisconnected"));
  });
  it("traite 403 et 404", () => {
    expect(socialErrorMessage(t, err(403, {}))).toBe(t("social.errors.forbidden"));
    expect(socialErrorMessage(t, err(404, {}))).toBe(t("social.errors.notFound"));
  });
});

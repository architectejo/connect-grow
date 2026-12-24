import { describe, expect, it } from "vitest";
import i18n from "@/i18n";
import { formatPrice } from "@/lib/format";
import { downloadErrorCode, isUnreadable, submissionDownloadErrorMessage, submissionPrice } from "./tender-submissions";

const t = i18n.t.bind(i18n);
const jsonBlob = (body: unknown) => new Blob([JSON.stringify(body)], { type: "application/json" });
const unreadable503 = () => ({ response: { status: 503, data: jsonBlob({ detail: "Indisponible.", code: "submission_unreadable" }) } });

describe("isUnreadable", () => {
  it("vrai seulement si le serveur le signale ; champ absent (serveur antérieur) : lisible", () => {
    expect(isUnreadable({ unreadable: true })).toBe(true);
    expect(isUnreadable({ unreadable: false })).toBe(false);
    expect(isUnreadable({})).toBe(false);
  });
});

describe("submissionPrice", () => {
  it("montant formaté pour une soumission lisible", () => {
    expect(submissionPrice({ amount: "4500.00", currency: "USD" })).toBe(formatPrice("4500.00", "USD"));
  });

  it("« — » sans montant ou sans devise, jamais NaN ni undefined", () => {
    expect(submissionPrice({ amount: null, currency: null })).toBe("—");
    expect(submissionPrice({ amount: "10.00", currency: null })).toBe("—");
  });
});

describe("downloadErrorCode", () => {
  it("lit le code dans un corps d'erreur reçu en Blob (téléchargement en responseType blob)", async () => {
    expect(await downloadErrorCode(unreadable503())).toBe("submission_unreadable");
  });

  it("lit le code d'un corps déjà décodé", async () => {
    expect(await downloadErrorCode({ response: { status: 503, data: { detail: "x", code: "submission_unreadable" } } })).toBe("submission_unreadable");
  });

  it("undefined pour un corps vide, non JSON, sans code, trop long ou absent (réseau)", async () => {
    expect(await downloadErrorCode({ response: { status: 503, data: new Blob() } })).toBeUndefined();
    expect(await downloadErrorCode({ response: { status: 503, data: new Blob(["<html>Maintenance</html>"], { type: "text/html" }) } })).toBeUndefined();
    expect(await downloadErrorCode({ response: { status: 503, data: jsonBlob({ detail: "x" }) } })).toBeUndefined();
    expect(await downloadErrorCode({ response: { status: 503, data: jsonBlob({ code: "submission_unreadable", pad: "x".repeat(5000) }) } })).toBeUndefined();
    expect(await downloadErrorCode({ message: "Network Error" })).toBeUndefined();
  });
});

describe("submissionDownloadErrorMessage", () => {
  it("503 submission_unreadable : message dédié, pas le message générique", async () => {
    const message = await submissionDownloadErrorMessage(t, unreadable503());
    expect(message).toBe(t("tenders.unreadable.downloadError"));
    expect(message).not.toBe(t("recruitment.errors.downloadFailed"));
  });

  it("503 sans ce code (maintenance) : message d'échec commun", async () => {
    expect(await submissionDownloadErrorMessage(t, { response: { status: 503, data: new Blob(["<html></html>"], { type: "text/html" }) } })).toBe(
      t("recruitment.errors.downloadFailed"),
    );
  });

  it("le code seul ne suffit pas : il faut le statut 503", async () => {
    expect(await submissionDownloadErrorMessage(t, { response: { status: 500, data: jsonBlob({ code: "submission_unreadable" }) } })).toBe(
      t("recruitment.errors.downloadFailed"),
    );
  });

  it("les autres erreurs gardent leur texte : 403, 404", async () => {
    expect(await submissionDownloadErrorMessage(t, { response: { status: 403, data: new Blob() } })).toBe(t("recruitment.errors.downloadForbidden"));
    expect(await submissionDownloadErrorMessage(t, { response: { status: 404, data: new Blob() } })).toBe(t("recruitment.errors.downloadNotFound"));
  });
});

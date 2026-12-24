import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import apiClient from "@/api/client";
import i18n from "@/i18n";
import { isRecruitmentPrivateRequest } from "./cache-rules";
import { isContextScopedRequest } from "./context-header";
import { isContextDependentQuery } from "./active-context";
import {
  apiRelativePath,
  applicationFormData,
  bidFormData,
  checkPdf,
  downloadErrorMessage,
  downloadPrivatePdf,
  fieldErrors,
  normalizeAmount,
  recruitmentErrorMessage,
  sealedInfo,
  toApiDateTime,
  toLocalInput,
  validateApplication,
  validateBid,
  validateJobDraft,
  validateTenderDraft,
  emptyJobDraft,
  emptyTenderDraft,
} from "./recruitment";

const t = i18n.t.bind(i18n);
const pdf = (size = 1000, name = "cv.pdf", type = "application/pdf") => ({ name, type, size }) as File;
const httpError = (status: number, data: unknown = {}) => ({ response: { status, data } });
const FUTURE = "2099-01-01T10:00";

describe("checkPdf", () => {
  it("accepte un PDF de taille correcte", () => expect(checkPdf(pdf(), 5)).toBeNull());
  it("refuse un autre type", () => expect(checkPdf(pdf(1000, "cv.png", "image/png"), 5)).toEqual({ kind: "format" }));
  it("se rabat sur l'extension quand le type est inconnu", () => {
    expect(checkPdf(pdf(1000, "cv.PDF", ""), 5)).toBeNull();
    expect(checkPdf(pdf(1000, "cv.docx", ""), 5)).toEqual({ kind: "format" });
  });
  it("refuse un fichier vide ou trop lourd", () => {
    expect(checkPdf(pdf(0), 5)).toEqual({ kind: "empty" });
    expect(checkPdf(pdf(5 * 1024 * 1024 + 1), 5)).toEqual({ kind: "size", size: 5 * 1024 * 1024 + 1 });
    expect(checkPdf(pdf(5 * 1024 * 1024), 5)).toBeNull();
  });
});

describe("candidature", () => {
  const form = { cv_max_mb: 5, message_max_length: 10 };
  it("exige le CV et le consentement", () => {
    expect(validateApplication({ message: "", consent: false, cv: null }, form)).toEqual({ cv: "cvRequired", consent: "consentRequired" });
  });
  it("contrôle le type, la taille et la longueur du message", () => {
    expect(validateApplication({ message: "x".repeat(11), consent: true, cv: pdf(1000, "a.png", "image/png") }, form)).toEqual({
      cv: "cvFormat",
      message: "messageLength",
    });
    expect(validateApplication({ message: "ok", consent: true, cv: pdf() }, form)).toEqual({});
  });
  it("envoie le consentement à true et ne contient ni téléphone ni e-mail", () => {
    const data = applicationFormData({ message: " Bonjour ", consent: true, cv: pdf() });
    expect(data.get("consent")).toBe("true");
    expect(data.get("message")).toBe("Bonjour");
    expect(data.has("cv")).toBe(true);
    expect([...data.keys()].sort()).toEqual(["consent", "cv", "message"]);
  });
});

describe("soumission", () => {
  const form = { document_max_mb: 10, note_max_length: 5 };
  it("normalise le montant (virgule, deux décimales, strictement positif)", () => {
    expect(normalizeAmount("4500,50")).toBe("4500.50");
    expect(normalizeAmount("4 500")).toBe("4500");
    expect(normalizeAmount("0")).toBe("");
    expect(normalizeAmount("12.345")).toBe("");
    expect(normalizeAmount("-3")).toBe("");
    expect(normalizeAmount("abc")).toBe("");
  });
  it("valide montant, document et note", () => {
    expect(validateBid({ amount: "", currency: "USD", note: "", document: null }, form)).toEqual({ amount: "amount", document: "documentRequired" });
    expect(validateBid({ amount: "10", currency: "USD", note: "123456", document: pdf(11 * 1024 * 1024) }, form)).toEqual({ document: "documentSize", note: "noteLength" });
    expect(validateBid({ amount: "10", currency: "CDF", note: "", document: pdf() }, form)).toEqual({});
  });
  it("le corps multipart porte le montant normalisé, la devise et le document", () => {
    const data = bidFormData({ amount: "4500,5", currency: "USD", note: "", document: pdf(1000, "o.pdf") });
    expect(data.get("amount")).toBe("4500.5");
    expect(data.get("currency")).toBe("USD");
    expect(data.has("document")).toBe(true);
    expect(data.has("note")).toBe(false);
  });
});

describe("formulaires émetteur", () => {
  it("offre d'emploi : intitulé, contrat, description et date future", () => {
    expect(Object.keys(validateJobDraft(emptyJobDraft())).sort()).toEqual(["contractType", "deadline", "description", "title"]);
    const ok = { ...emptyJobDraft(), title: "Comptable senior", contractType: "CDI" as const, description: "x", deadline: FUTURE };
    expect(validateJobDraft(ok)).toEqual({});
    expect(validateJobDraft({ ...ok, deadline: "2000-01-01T10:00" })).toEqual({ deadline: "deadlinePast" });
    expect(validateJobDraft({ ...ok, deadline: "2000-01-01T10:00" }, new Date(), true)).toEqual({});
  });
  it("appel d'offres : référence, objet, date future, instructions hors plateforme", () => {
    const ok = { ...emptyTenderDraft(), reference: "ao-1", title: "Fourniture de bureau", description: "x", closesAt: FUTURE };
    expect(validateTenderDraft(ok)).toEqual({});
    expect(validateTenderDraft({ ...ok, submissionMode: "OFFLINE" })).toEqual({ offlineInstructions: "offlineInstructions" });
    expect(validateTenderDraft({ ...ok, closesAt: "2000-01-01T10:00" })).toEqual({ closesAt: "closesAtPast" });
  });
  it("convertit les dates à l'heure de Kinshasa", () => {
    expect(toApiDateTime("2026-12-12T17:00")).toBe("2026-12-12T17:00:00+01:00");
    expect(toApiDateTime("n'importe quoi")).toBe("");
    expect(toLocalInput("2026-12-12T16:00:00+00:00")).toBe("2026-12-12T17:00");
  });
});

describe("erreurs", () => {
  it("un code métier donne son texte français, jamais le detail du serveur", () => {
    const message = recruitmentErrorMessage(t, httpError(409, { detail: "Already applied", code: "already_applied" }));
    expect(message).toBe(t("recruitment.errors.already_applied"));
    expect(message).not.toContain("Already");
  });
  it("traite 403 submissions_sealed comme un refus attendu et lit le nombre", () => {
    const error = httpError(403, { detail: "x", code: "submissions_sealed", submissions_count: 3, closes_at: "2026-12-12T17:00:00+01:00" });
    expect(sealedInfo(error)).toEqual({ submissionsCount: 3, closesAt: "2026-12-12T17:00:00+01:00" });
    expect(recruitmentErrorMessage(t, error)).toBe(t("recruitment.errors.submissions_sealed"));
    expect(sealedInfo(httpError(403, { code: "DENY_PERMISSION" }))).toBeNull();
    expect(sealedInfo(httpError(409, { code: "submissions_sealed" }))).toBeNull();
  });
  it("réseau coupé, champs invalides et 5xx", () => {
    expect(recruitmentErrorMessage(t, new (class extends Error {})("x") as never)).toBeTypeOf("string");
    expect(recruitmentErrorMessage(t, { isAxiosError: true, response: undefined } as never)).toBeTypeOf("string");
    expect(recruitmentErrorMessage(t, httpError(400, { cv: ["Fichier invalide."] }))).toBe(t("recruitment.errors.invalidFields"));
    expect(recruitmentErrorMessage(t, httpError(500, "<html>"))).toBe(t("errors.server"));
  });
  it("les erreurs de champ du serveur sont lues, pas celles d'un code métier", () => {
    expect(fieldErrors(httpError(400, { cv: ["Fichier invalide."], consent: ["Obligatoire."] }))).toEqual({ cv: "Fichier invalide.", consent: "Obligatoire." });
    expect(fieldErrors(httpError(409, { detail: "x", code: "offer_closed" }))).toEqual({});
  });
  it("un téléchargement refusé dit 403 ou 404 selon le statut (le corps est un blob)", () => {
    expect(downloadErrorMessage(t, { response: { status: 403, data: new Blob() } })).toBe(t("recruitment.errors.downloadForbidden"));
    expect(downloadErrorMessage(t, { response: { status: 404, data: new Blob() } })).toBe(t("recruitment.errors.downloadNotFound"));
  });
});

describe("téléchargement privé", () => {
  const url = "/api/v1/tenders/submissions/x/document/";
  /** Erreur telle qu'axios la rend avec `responseType: "blob"` : le JSON du serveur est dans un Blob. */
  const blobError = (status: number, body: unknown) => {
    const text = typeof body === "string" ? body : JSON.stringify(body);
    return httpError(status, Object.assign(new Blob([text], { type: "application/json" }), { text: async () => text }));
  };
  beforeEach(() => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("demande un PDF et accepte le JSON : `application/pdf` seul est refusé en 406 par le serveur", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: new Blob(["%PDF-1.4"], { type: "application/pdf" }) });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await downloadPrivatePdf("/api/v1/jobs/applications/abc/cv/", "cv-abc.pdf");
    expect(get).toHaveBeenCalledWith("jobs/applications/abc/cv/", {
      responseType: "blob",
      headers: { Accept: "application/pdf, application/json" },
    });
    expect(click).toHaveBeenCalledTimes(1);
  });

  it.each([
    [403, { code: "submissions_sealed", submissions_count: 1 }, "submissions_sealed"],
    [403, { code: "DENY_PERMISSION" }, "downloadForbidden"],
    [404, { code: "submission_not_found" }, "downloadNotFound"],
    [406, { code: "not_acceptable" }, "downloadFailed"],
    [500, "<html>", "downloadFailed"],
  ])("refus %i %j reçu en blob : message « %s », rien n'est enregistré", async (status, body, key) => {
    vi.spyOn(apiClient, "get").mockRejectedValue(blobError(status, body));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const error = await downloadPrivatePdf(url, "x.pdf").catch((e: unknown) => e);
    expect(downloadErrorMessage(t, error)).toBe(t(`recruitment.errors.${key}`));
    expect(click).not.toHaveBeenCalled();
  });

  it("ramène un chemin d'API complet au chemin relatif du client", () => {
    expect(apiRelativePath("/api/v1/jobs/applications/abc/cv/")).toBe("jobs/applications/abc/cv/");
    expect(apiRelativePath("http://localhost:8000/api/v1/tenders/submissions/x/document/")).toBe("tenders/submissions/x/document/");
  });
});

describe("profil actif et cache", () => {
  it("le profil actif accompagne seulement les appels du soumissionnaire", () => {
    expect(isContextScopedRequest("POST", "tenders/T1/submissions/")).toBe(true);
    expect(isContextScopedRequest("GET", "tenders/T1/my-submission/")).toBe(true);
    expect(isContextScopedRequest("DELETE", "tenders/T1/my-submission/")).toBe(true);
    expect(isContextScopedRequest("GET", "tenders/submissions/mine/")).toBe(true);
    // espace émetteur (chemin), lecture publique, document et candidatures : jamais d'en-tête
    expect(isContextScopedRequest("GET", "tenders/organizations/O1/tenders/T1/submissions/")).toBe(false);
    expect(isContextScopedRequest("GET", "tenders/T1/")).toBe(false);
    expect(isContextScopedRequest("GET", "tenders/submissions/S1/document/")).toBe(false);
    expect(isContextScopedRequest("POST", "jobs/offers/J1/apply/")).toBe(false);
    expect(isContextScopedRequest("GET", "jobs/applications/mine/")).toBe(false);
  });
  it("les soumissions du profil actif sont réinitialisées au changement de profil", () => {
    expect(isContextDependentQuery(["tenders", "bidder", "mine"])).toBe(true);
    expect(isContextDependentQuery(["tenders", "list", {}])).toBe(false);
  });
  const match = (path: string) => isRecruitmentPrivateRequest({ url: new URL(path, "http://localhost") });
  it("CV, candidatures, soumissions et espace organisation : réseau seul", () => {
    for (const path of [
      "/api/v1/jobs/applications/mine/",
      "/api/v1/jobs/applications/ID/cv/",
      "/api/v1/jobs/organizations/ID/offers/",
      "/api/v1/jobs/offers/ID/my-application/",
      "/api/v1/tenders/organizations/ID/tenders/ID/submissions/",
      "/api/v1/tenders/submissions/ID/document/",
      "/api/v1/tenders/ID/my-submission/",
    ]) {
      expect(match(path), path).toBe(true);
    }
  });
  it("les offres et appels publics ne sont pas concernés", () => {
    expect(match("/api/v1/jobs/offers/")).toBe(false);
    expect(match("/api/v1/jobs/offers/ID/")).toBe(false);
    expect(match("/api/v1/tenders/")).toBe(false);
    expect(match("/api/v1/tenders/ID/")).toBe(false);
  });
  it("la configuration PWA la déclare en NetworkOnly avant toute règle de cache", () => {
    const config = readFileSync(resolve(process.cwd(), "vite.config.ts"), "utf-8");
    const rule = config.search(/urlPattern:\s*isRecruitmentPrivateRequest,\s*handler:\s*"NetworkOnly"/);
    expect(rule).toBeGreaterThan(-1);
    expect(rule).toBeLessThan(config.indexOf('handler: "CacheFirst"'));
    expect(rule).toBeLessThan(config.indexOf('handler: "StaleWhileRevalidate"'));
  });
});

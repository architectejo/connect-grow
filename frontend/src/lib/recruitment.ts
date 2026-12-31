import type { TFunction } from "i18next";
import apiClient from "@/api/client";
import type { ApplicationStatus, ContractType, JobOfferBody, ManagedJobOffer, ManagedTender, ScreeningKind, ScreeningQuestion, ScreeningQuestionBody, TenderBody, TenderStatus } from "@/api/types";
import { describeApiError, isNetworkError } from "@/lib/api-errors";
import { apiErrorCode, blobText, httpStatus } from "@/lib/errors";
import { DISPLAY_TIME_ZONE, formatClockTime, formatLongDate } from "@/lib/format";
import { parseApiErrors } from "@/lib/validation-core";

// Logique pure des emplois, candidatures et appels d'offres (contrat DEMO-E). Aucun CV ni document n'est lu, copié
// ni journalisé ici : le contenu d'un fichier ne quitte jamais l'envoi ou le téléchargement.

export const CONTRACT_TYPES: ContractType[] = ["CDI", "CDD", "STAGE", "FREELANCE", "TEMPORAIRE", "BENEVOLAT"];
export const APPLICATION_STATUSES: ApplicationStatus[] = ["RECEIVED", "SHORTLISTED", "INTERVIEW", "SELECTED", "REJECTED"];
export const TENDER_STATUSES: TenderStatus[] = ["PUBLISHED", "CLOSED", "AWARDED", "CANCELLED"];

// --- Fichiers PDF (CV, documents de soumission) ---

export const PDF_ACCEPT_ATTR = ".pdf,application/pdf";
const PDF_EXTENSION = /\.pdf$/i;

export type PdfProblem = { kind: "format" } | { kind: "empty" } | { kind: "size"; size: number };

/** null si le fichier peut être envoyé. Le serveur vérifie à nouveau le contenu réel (PDF sans script ni pièce jointe). */
export function checkPdf(file: Pick<File, "name" | "type" | "size">, maxMb: number): PdfProblem | null {
  const typeOk = file.type ? file.type === "application/pdf" : PDF_EXTENSION.test(file.name);
  if (!typeOk) return { kind: "format" };
  if (file.size <= 0) return { kind: "empty" };
  if (file.size > maxMb * 1024 * 1024) return { kind: "size", size: file.size };
  return null;
}

// --- Dates (Kinshasa : UTC+1 toute l'année) ---

const KINSHASA_OFFSET = "+01:00";

/** Valeur d'un champ datetime-local (heure de Kinshasa) vers un instant ISO ; chaîne vide si invalide. */
export function toApiDateTime(local: string): string {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(local) ? `${local}:00${KINSHASA_OFFSET}` : "";
}

/** Instant ISO vers la valeur d'un champ datetime-local, à l'heure de Kinshasa. */
export function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: DISPLAY_TIME_ZONE,
  }).formatToParts(date);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}`;
}

/** « 12 décembre 2026 à 17:00 » (heure de Kinshasa), avec l'année : une échéance peut être loin. */
export function formatDeadline(iso: string, atLabel: string): string {
  const day = formatLongDate(iso);
  return day ? `${day} ${atLabel} ${formatClockTime(iso)}` : "";
}

// --- Messages d'erreur ---

/** Codes métier du contrat DEMO-E : chacun a son texte `recruitment.errors.<code>`. */
const RECRUITMENT_CODES = [
  "offer_not_found",
  "offer_closed",
  "already_applied",
  "cannot_apply_own_organization",
  "account_restricted",
  "application_limit_reached",
  "application_not_found",
  "application_withdrawn",
  "open_offer_limit_reached",
  "offer_has_applications",
  "screening_disabled",
  "screening_questions_locked",
  "bidder_context_required",
  "tender_not_found",
  "tender_closed",
  "tender_cancelled",
  "offline_submission_only",
  "own_tender",
  "submission_not_found",
  "submissions_sealed",
  "reference_taken",
  "tender_has_submissions",
  "tender_already_awarded",
  "tender_not_closed",
] as const;
export type RecruitmentCode = (typeof RECRUITMENT_CODES)[number];

export const isRecruitmentCode = (code: unknown): code is RecruitmentCode =>
  typeof code === "string" && (RECRUITMENT_CODES as readonly string[]).includes(code);

/** Erreurs par champ du serveur (`cv`, `message`, `consent`, `amount`, `deadline`…), un message par champ. */
export function fieldErrors(error: unknown): Record<string, string> {
  if (isNetworkError(error) || !apiErrorCode(error)) return parseApiErrors(error).fields;
  return {};
}

/** Tous les messages du serveur pour un champ (liste, ou objet imbriqué), dans l'ordre reçu. */
export function fieldMessages(error: unknown, field: string): string[] {
  const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  const collect = (value: unknown): string[] => {
    if (typeof value === "string") return [value];
    return value && typeof value === "object" ? Object.values(value).flatMap(collect) : [];
  };
  return collect(data?.[field]);
}

/**
 * Texte français d'une erreur du module. Un code métier connu donne son texte dédié (jamais le `detail` du serveur) ;
 * un 403 de permission dit de demander à un administrateur ; sinon le texte général de l'application.
 */
export function recruitmentErrorMessage(t: TFunction, error: unknown, fallbackKey = "recruitment.errors.generic"): string {
  if (isNetworkError(error)) return t("recruitment.errors.network");
  const code = apiErrorCode(error);
  if (isRecruitmentCode(code)) return t(`recruitment.errors.${code}`);
  const status = httpStatus(error);
  if (status === 403) return describeApiError(error, { inOrganization: true });
  if (status === 429) return describeApiError(error);
  const { fields, general } = parseApiErrors(error);
  const firstField = Object.values(fields)[0];
  if (status === 400 && (firstField || general)) return t("recruitment.errors.invalidFields");
  return status !== undefined && status >= 500 ? t("errors.server") : t(fallbackKey);
}

/** Message d'un téléchargement de fichier privé : le statut suffit, sauf le 403 des soumissions encore scellées. */
export function downloadErrorMessage(t: TFunction, error: unknown): string {
  if (isNetworkError(error)) return t("recruitment.errors.network");
  if (sealedInfo(error)) return t("recruitment.errors.submissions_sealed");
  const status = httpStatus(error);
  if (status === 403) return t("recruitment.errors.downloadForbidden");
  if (status === 404) return t("recruitment.errors.downloadNotFound");
  if (status === 429) return describeApiError(error);
  return t("recruitment.errors.downloadFailed");
}

/** Refus « soumissions scellées » (403) : le nombre de soumissions et la date de clôture sont dans le corps. */
export interface SealedInfo {
  submissionsCount: number;
  closesAt: string | null;
}
export function sealedInfo(error: unknown): SealedInfo | null {
  if (httpStatus(error) !== 403 || apiErrorCode(error) !== "submissions_sealed") return null;
  const data = (error as { response?: { data?: { submissions_count?: unknown; closes_at?: unknown } } }).response?.data;
  return {
    submissionsCount: typeof data?.submissions_count === "number" ? data.submissions_count : 0,
    closesAt: typeof data?.closes_at === "string" ? data.closes_at : null,
  };
}

// --- Téléchargement d'un fichier privé (CV, document de soumission) ---

/** `cv_url` et `document_url` sont des chemins d'API complets (`/api/v1/...`) : on les ramène au chemin relatif du client. */
export function apiRelativePath(url: string): string {
  const path = url.replace(/^https?:\/\/[^/]+/i, "");
  return path.replace(/^\/?api\/v\d+\//, "").replace(/^\/+/, "");
}

/**
 * `application/json` est obligatoire : DRF négocie ses propres formats avant d'exécuter la vue et n'a pas de rendu PDF.
 * `application/pdf` seul donne un 406, quels que soient les droits ; les refus arrivent aussi en JSON.
 */
export const PDF_REQUEST_ACCEPT = "application/pdf, application/json";

/** Le corps d'une erreur de téléchargement arrive en blob : relu en JSON pour que son `code` reste lisible. */
async function withJsonBody(error: unknown): Promise<unknown> {
  const response = (error as { response?: { data?: unknown } } | null)?.response;
  if (response?.data instanceof Blob) {
    try {
      response.data = JSON.parse(await blobText(response.data));
    } catch {
      response.data = {};
    }
  }
  return error;
}

/**
 * Télécharge un PDF avec le jeton, en blob, puis le propose à l'enregistrement. Aucune URL publique, aucun cache :
 * l'URL d'objet est révoquée aussitôt. Le contenu n'est jamais journalisé.
 */
export async function downloadPrivatePdf(url: string, filename: string): Promise<void> {
  const response = await apiClient
    .get<Blob>(apiRelativePath(url), { responseType: "blob", headers: { Accept: PDF_REQUEST_ACCEPT } })
    .catch(async (error: unknown) => {
      throw await withJsonBody(error);
    });
  const blob = response.data instanceof Blob ? response.data : new Blob([response.data as BlobPart], { type: "application/pdf" });
  const objectUrl = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
  }
}

// --- Statuts : tons visuels ---

export const APPLICATION_TONE: Record<ApplicationStatus, string> = {
  RECEIVED: "bg-muted text-muted-foreground",
  SHORTLISTED: "bg-primary/10 text-primary",
  INTERVIEW: "bg-primary/10 text-primary",
  SELECTED: "bg-success/10 text-success",
  REJECTED: "bg-destructive/10 text-destructive",
  WITHDRAWN: "bg-muted text-muted-foreground",
};

export const TENDER_TONE: Record<TenderStatus, string> = {
  PUBLISHED: "bg-success/10 text-success",
  CLOSED: "bg-warning/15 text-foreground",
  AWARDED: "bg-primary/10 text-primary",
  CANCELLED: "bg-muted text-muted-foreground",
};

/** Une candidature peut être retirée tant qu'elle n'est pas déjà retirée. */
export const canWithdraw = (status: ApplicationStatus): boolean => status !== "WITHDRAWN";

// --- Formulaire d'offre d'emploi ---

export interface JobDraft {
  title: string;
  contractType: ContractType | "";
  description: string;
  deadline: string;
  cityId: string;
  requirementsEssential: string;
  requirementsPreferred: string;
  salaryText: string;
}

export const emptyJobDraft = (): JobDraft => ({
  title: "", contractType: "", description: "", deadline: "", cityId: "", requirementsEssential: "", requirementsPreferred: "", salaryText: "",
});

export const jobDraftFrom = (offer: ManagedJobOffer): JobDraft => ({
  title: offer.title,
  contractType: offer.contract_type,
  description: offer.description,
  deadline: toLocalInput(offer.deadline),
  cityId: offer.city?.id ?? "",
  requirementsEssential: offer.requirements_essential,
  requirementsPreferred: offer.requirements_preferred,
  salaryText: offer.salary_text,
});

export type JobDraftErrors = Partial<Record<"title" | "contractType" | "description" | "deadline" | "salaryText", string>>;

/** Erreurs par champ (clés `jobs.form.errors.*`). `allowPastDeadline` : offre déjà fermée, dont la date limite est passée. */
export function validateJobDraft(draft: JobDraft, now: Date = new Date(), allowPastDeadline = false): JobDraftErrors {
  const errors: JobDraftErrors = {};
  const title = draft.title.trim();
  if (title.length < 5 || title.length > 150) errors.title = "title";
  if (!draft.contractType) errors.contractType = "contractType";
  if (!draft.description.trim()) errors.description = "description";
  const deadline = toApiDateTime(draft.deadline);
  if (!deadline) errors.deadline = "deadline";
  else if (!allowPastDeadline && new Date(deadline).getTime() <= now.getTime()) errors.deadline = "deadlinePast";
  if (draft.salaryText.trim().length > 120) errors.salaryText = "salary";
  return errors;
}

export function jobPayload(draft: JobDraft, status?: "DRAFT" | "PUBLISHED" | "CLOSED"): JobOfferBody {
  return {
    title: draft.title.trim(),
    contract_type: draft.contractType || undefined,
    description: draft.description.trim(),
    deadline: toApiDateTime(draft.deadline),
    city_id: draft.cityId || null,
    requirements_essential: draft.requirementsEssential.trim(),
    requirements_preferred: draft.requirementsPreferred.trim(),
    salary_text: draft.salaryText.trim(),
    ...(status ? { status } : {}),
  };
}

// --- Questions de présélection (ECA-09-S2) ---

export const SCREENING_KINDS: ScreeningKind[] = ["YES_NO", "SINGLE_CHOICE", "SHORT_TEXT"];

export interface ScreeningDraft {
  /** Clé locale d'affichage, jamais envoyée. */
  key: string;
  id?: string;
  kind: ScreeningKind;
  text: string;
  required: boolean;
  options: string[];
}

let screeningSequence = 0;
const screeningKey = () => `q${++screeningSequence}`;

export const emptyScreeningQuestion = (): ScreeningDraft => ({ key: screeningKey(), kind: "YES_NO", text: "", required: false, options: [] });

export const screeningDraftsFrom = (questions: ScreeningQuestion[] | undefined): ScreeningDraft[] =>
  (questions ?? []).map((q) => ({ key: screeningKey(), id: q.id, kind: q.kind, text: q.text, required: q.required, options: [...q.options] }));

/** Changement de type : un choix unique part avec deux choix vides ; les choix saisis sont conservés pour un retour. */
export const withScreeningKind = (question: ScreeningDraft, kind: ScreeningKind): ScreeningDraft => ({
  ...question,
  kind,
  options: kind === "SINGLE_CHOICE" && question.options.length < 2 ? [...question.options, "", ""].slice(0, 2) : question.options,
});

export function moveItem<T>(list: T[], index: number, step: -1 | 1): T[] {
  const target = index + step;
  if (target < 0 || target >= list.length) return list;
  const next = [...list];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

/** Même normalisation que le serveur : espaces et retours à la ligne réduits à un espace. */
const oneLine = (value: string) => value.replace(/\s+/g, " ").trim();
const filledOptions = (options: string[]) => options.map(oneLine).filter(Boolean);

export type ScreeningError = "text" | "optionsMin" | "optionsDuplicate";

/**
 * Forme seulement (clés `jobs.screening.errors.*`), par clé locale. Les longueurs, le nombre et les termes refusés
 * restent au serveur : une limite abaissée ne doit pas bloquer les questions existantes.
 */
export function validateScreening(questions: ScreeningDraft[]): Record<string, ScreeningError> {
  const errors: Record<string, ScreeningError> = {};
  for (const question of questions) {
    if (!oneLine(question.text)) errors[question.key] = "text";
    else if (question.kind === "SINGLE_CHOICE") {
      const options = filledOptions(question.options);
      if (options.length < 2) errors[question.key] = "optionsMin";
      else if (new Set(options.map((o) => o.toLocaleLowerCase("fr"))).size !== options.length) errors[question.key] = "optionsDuplicate";
    }
  }
  return errors;
}

/** Liste complète envoyée au serveur, dans l'ordre affiché ; les choix vides sont ignorés. */
export function screeningPayload(questions: ScreeningDraft[]): ScreeningQuestionBody[] {
  return questions.map((q) => ({
    ...(q.id ? { id: q.id } : {}),
    kind: q.kind,
    text: oneLine(q.text),
    required: q.required,
    ...(q.kind === "SINGLE_CHOICE" ? { options: filledOptions(q.options) } : {}),
  }));
}

// --- Candidature ---

export interface ApplicationDraft {
  message: string;
  consent: boolean;
  cv: File | null;
}

export type ApplicationErrors = Partial<Record<"cv" | "message" | "consent", string>>;

/** Erreurs locales (clés `jobs.apply.errors.*`) ; le serveur contrôle à nouveau. */
export function validateApplication(draft: ApplicationDraft, form: { cv_max_mb: number; message_max_length: number }): ApplicationErrors {
  const errors: ApplicationErrors = {};
  if (!draft.cv) errors.cv = "cvRequired";
  else {
    const problem = checkPdf(draft.cv, form.cv_max_mb);
    if (problem) errors.cv = problem.kind === "format" ? "cvFormat" : problem.kind === "empty" ? "cvEmpty" : "cvSize";
  }
  if (draft.message.length > form.message_max_length) errors.message = "messageLength";
  if (!draft.consent) errors.consent = "consentRequired";
  return errors;
}

/** Corps multipart : le consentement est envoyé `true`, jamais déduit. */
export function applicationFormData(draft: ApplicationDraft): FormData {
  const data = new FormData();
  if (draft.cv) data.append("cv", draft.cv);
  if (draft.message.trim()) data.append("message", draft.message.trim());
  data.append("consent", "true");
  return data;
}

// --- Appel d'offres : formulaire émetteur ---

export interface TenderDraft {
  reference: string;
  title: string;
  description: string;
  closesAt: string;
  categoryId: string;
  cityId: string;
  conditions: string;
  submissionMode: "ONLINE" | "OFFLINE";
  offlineInstructions: string;
}

export const emptyTenderDraft = (): TenderDraft => ({
  reference: "", title: "", description: "", closesAt: "", categoryId: "", cityId: "", conditions: "", submissionMode: "ONLINE", offlineInstructions: "",
});

export const tenderDraftFrom = (tender: ManagedTender): TenderDraft => ({
  reference: tender.reference,
  title: tender.title,
  description: tender.description,
  closesAt: toLocalInput(tender.closes_at),
  categoryId: tender.category?.id ?? "",
  cityId: tender.city?.id ?? "",
  conditions: tender.conditions,
  submissionMode: tender.submission_mode,
  offlineInstructions: tender.offline_instructions,
});

export type TenderDraftErrors = Partial<Record<"reference" | "title" | "description" | "closesAt" | "offlineInstructions", string>>;

export function validateTenderDraft(draft: TenderDraft, now: Date = new Date()): TenderDraftErrors {
  const errors: TenderDraftErrors = {};
  const reference = draft.reference.trim();
  if (!reference || reference.length > 50) errors.reference = "reference";
  const title = draft.title.trim();
  if (title.length < 5 || title.length > 150) errors.title = "title";
  if (!draft.description.trim()) errors.description = "description";
  const closesAt = toApiDateTime(draft.closesAt);
  if (!closesAt) errors.closesAt = "closesAt";
  else if (new Date(closesAt).getTime() <= now.getTime()) errors.closesAt = "closesAtPast";
  if (draft.submissionMode === "OFFLINE" && !draft.offlineInstructions.trim()) errors.offlineInstructions = "offlineInstructions";
  return errors;
}

/** Corps de création ; en modification, seules les valeurs changées partent (la date seule dès qu'une soumission existe). */
export function tenderPayload(draft: TenderDraft): TenderBody {
  return {
    reference: draft.reference.trim(),
    title: draft.title.trim(),
    description: draft.description.trim(),
    closes_at: toApiDateTime(draft.closesAt),
    category_id: draft.categoryId || null,
    city_id: draft.cityId || null,
    conditions: draft.conditions.trim(),
    submission_mode: draft.submissionMode,
    offline_instructions: draft.offlineInstructions.trim(),
  };
}

// --- Soumission à un appel d'offres ---

export interface BidDraft {
  amount: string;
  currency: "USD" | "CDF";
  note: string;
  document: File | null;
}

export type BidErrors = Partial<Record<"amount" | "document" | "note", string>>;

const AMOUNT = /^\d{1,12}([.,]\d{1,2})?$/;

/** Montant au format de l'API (point décimal) ; chaîne vide si invalide ou nul. */
export function normalizeAmount(raw: string): string {
  const value = raw.trim().replace(/\s/g, "");
  if (!AMOUNT.test(value)) return "";
  const normalized = value.replace(",", ".");
  return Number.parseFloat(normalized) > 0 ? normalized : "";
}

export function validateBid(draft: BidDraft, form: { document_max_mb: number; note_max_length: number }): BidErrors {
  const errors: BidErrors = {};
  if (!normalizeAmount(draft.amount)) errors.amount = "amount";
  if (!draft.document) errors.document = "documentRequired";
  else {
    const problem = checkPdf(draft.document, form.document_max_mb);
    if (problem) errors.document = problem.kind === "format" ? "documentFormat" : problem.kind === "empty" ? "documentEmpty" : "documentSize";
  }
  if (draft.note.length > form.note_max_length) errors.note = "noteLength";
  return errors;
}

export function bidFormData(draft: BidDraft): FormData {
  const data = new FormData();
  data.append("amount", normalizeAmount(draft.amount));
  data.append("currency", draft.currency);
  if (draft.document) data.append("document", draft.document);
  if (draft.note.trim()) data.append("note", draft.note.trim());
  return data;
}

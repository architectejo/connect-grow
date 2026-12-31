import type { ActiveContext } from "@/contexts/ActiveContextContext";
import type { EventCard, EventCategory, EventCategoryRef, EventFormValues, EventOrder, EventOrderStatus, EventStatus, EventTicketType, Ticket, TicketTypeBody } from "@/api/types";
import { API_URL } from "@/config/env";
import i18n from "@/i18n";
import { describeApiError, isDenyCode, isNetworkError } from "@/lib/api-errors";
import { describeBillingError } from "@/lib/billing";
import { apiErrorCode, httpStatus, isRateLimited, rateLimitMessage, retryAfterSeconds } from "@/lib/errors";
import { DISPLAY_TIME_ZONE } from "@/lib/format";

// Logique pure des événements et de la billetterie (contrat DEMO-D). Aucun jeton de QR n'est lu, copié ni écrit ici.

/** Kinshasa n'a pas d'heure d'été : UTC+1 toute l'année. */
const KINSHASA_OFFSET = "+01:00";

// --- Mois et calendrier ---

const MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/;
const pad = (n: number) => String(n).padStart(2, "0");

/** Mois courant à l'heure de Kinshasa, `AAAA-MM`. */
export function currentMonth(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", timeZone: DISPLAY_TIME_ZONE }).formatToParts(now);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}`;
}

export const isMonth = (value: string) => MONTH.test(value);

export function shiftMonth(month: string, delta: number): string {
  const match = MONTH.exec(month);
  if (!match) return month;
  const index = Number(match[1]) * 12 + (Number(match[2]) - 1) + delta;
  return `${Math.floor(index / 12)}-${pad((index % 12) + 1)}`;
}

/** Grille du mois, semaines du lundi au dimanche ; les cases hors du mois valent `null`, les autres `AAAA-MM-JJ`. */
export function buildMonthGrid(month: string): (string | null)[][] {
  const match = MONTH.exec(month);
  if (!match) return [];
  const year = Number(match[1]);
  const monthIndex = Number(match[2]) - 1;
  const daysInMonth = new Date(Date.UTC(year, monthIndex + 1, 0)).getUTCDate();
  const offset = (new Date(Date.UTC(year, monthIndex, 1)).getUTCDay() + 6) % 7; // lundi = 0
  const cells: (string | null)[] = [
    ...Array<null>(offset).fill(null),
    ...Array.from({ length: daysInMonth }, (_, i) => `${month}-${pad(i + 1)}`),
  ];
  while (cells.length % 7 !== 0) cells.push(null);
  return Array.from({ length: cells.length / 7 }, (_, row) => cells.slice(row * 7, row * 7 + 7));
}

/** Jour de l'événement à l'heure de Kinshasa, `AAAA-MM-JJ`. */
export function kinshasaDay(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: DISPLAY_TIME_ZONE }).format(d);
}

/** Regroupe des événements (déjà triés par date) par jour de début. */
export function groupByDay(events: EventCard[]): { date: string; events: EventCard[] }[] {
  const groups = new Map<string, EventCard[]>();
  for (const event of events) {
    const day = kinshasaDay(event.starts_at);
    groups.set(day, [...(groups.get(day) ?? []), event]);
  }
  return [...groups].map(([date, items]) => ({ date, events: items }));
}

/** Libellé du jour (`AAAA-MM-JJ`) : « samedi 20 décembre 2026 ». */
export function formatDayLabel(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return day;
  return new Intl.DateTimeFormat("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(
    new Date(Date.UTC(y, m - 1, d)),
  );
}

// --- Dates des formulaires (champs datetime-local, heure de Kinshasa) ---

/** `2026-12-20T18:00` (heure de Kinshasa) vers l'instant ISO avec décalage ; chaîne vide si la saisie est incomplète. */
export function toApiDateTime(local: string): string {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(local) ? `${local}:00${KINSHASA_OFFSET}` : "";
}

/** Instant ISO vers la valeur d'un champ datetime-local, à l'heure de Kinshasa. */
export function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: DISPLAY_TIME_ZONE,
  }).formatToParts(d);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}`;
}

// --- Validation du formulaire organisateur (bornes du contrat §6) ---

export interface EventDraft {
  title: string;
  description: string;
  cityId: string;
  communeId: string;
  venueName: string;
  address: string;
  startsAt: string;
  endsAt: string;
  /** Chaîne vide : sans catégorie (permis pour un brouillon). */
  categoryId: string;
}

export type EventFormErrors = Partial<Record<"title" | "description" | "cityId" | "venueName" | "startsAt" | "endsAt", string>>;

/** Erreurs par champ (clés i18n `events.form.errors.*`) ; objet vide si tout est valide. `datesLocked` : dates figées après publication. */
export function validateEventDraft(draft: EventDraft, datesLocked = false): EventFormErrors {
  const errors: EventFormErrors = {};
  const title = draft.title.trim();
  const description = draft.description.trim();
  if (title.length < 5 || title.length > 150) errors.title = "title";
  if (description.length < 10 || description.length > 5000) errors.description = "description";
  if (!draft.cityId) errors.cityId = "city";
  if (!draft.venueName.trim() || draft.venueName.trim().length > 150) errors.venueName = "venue";
  if (!datesLocked) {
    if (!toApiDateTime(draft.startsAt)) errors.startsAt = "startsAt";
    if (!toApiDateTime(draft.endsAt)) errors.endsAt = "endsAt";
    else if (!errors.startsAt && draft.endsAt <= draft.startsAt) errors.endsAt = "endsBeforeStart";
  }
  return errors;
}

/** Corps de l'API depuis le brouillon : `starts_at`, `ends_at` et `city_id` sont omis quand ils sont figés (après publication). */
export function eventPayload(draft: EventDraft, image: File | null, datesLocked = false): Partial<EventFormValues> {
  return {
    title: draft.title.trim(),
    description: draft.description.trim(),
    ...(datesLocked ? {} : { city_id: draft.cityId, starts_at: toApiDateTime(draft.startsAt), ends_at: toApiDateTime(draft.endsAt) }),
    commune_id: draft.communeId || null,
    venue_name: draft.venueName.trim(),
    address: draft.address.trim(),
    category_id: draft.categoryId || null,
    ...(image ? { image } : {}),
  };
}

// --- Catégorie (ECA-06-S1) ---

/** Champ « Catégorie » du formulaire : cible du bouton affiché quand la publication est refusée faute de catégorie. */
export const CATEGORY_FIELD_ID = "event-categoryId";

/** Choix du formulaire : les catégories proposées, plus celle que l'événement porte déjà si elle ne l'est plus. */
export function categoryOptions(categories: EventCategory[], current?: EventCategoryRef | null): EventCategoryRef[] {
  return current && !categories.some((c) => c.id === current.id) ? [...categories, current] : categories;
}

/** La valeur de l'adresse (`?category=`) désigne-t-elle cette catégorie ? Slug ou identifiant, sans tenir compte de la casse, comme le serveur. */
export function isCategoryParam(category: EventCategoryRef | null | undefined, value: string): boolean {
  const wanted = value.toLowerCase();
  return !!category && !!wanted && (category.slug === wanted || category.id.toLowerCase() === wanted);
}

type FieldRefusal = { response?: { status?: number; data?: unknown } };

/** Le serveur refuse-t-il ce champ (`400 {"<champ>": ["…"]}`) ? */
export function isFieldRefused(error: unknown, field: string): boolean {
  const { status, data } = (error as FieldRefusal | null)?.response ?? {};
  return status === 400 && !!data && typeof data === "object" && field in data;
}

/** Le reste du refus, sans un champ déjà signalé à sa place ; `null` s'il était seul en cause. */
export function withoutRefusedField(error: unknown, field: string): unknown {
  if (!isFieldRefused(error, field)) return error;
  const { response } = error as { response: { data: Record<string, unknown> } };
  const data = Object.fromEntries(Object.entries(response.data).filter(([key]) => key !== field));
  return Object.keys(data).length > 0 ? { response: { ...response, data } } : null;
}

/** JSON, ou multipart quand une image est jointe. */
export function toRequestBody(values: Partial<EventFormValues>): FormData | Record<string, unknown> {
  if (!values.image) {
    const { image: _image, ...json } = values;
    return json;
  }
  const form = new FormData();
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) continue;
    if (value === null) form.append(key, "");
    else form.append(key, value instanceof File ? value : String(value));
  }
  return form;
}

// --- Billets et commandes ---

/** Billet achetable maintenant : en vente et des places restantes. */
export const isBuyable = (type: EventTicketType): boolean => type.on_sale && !type.sold_out && type.remaining > 0;

/** Quantité maximale commandable pour un type. */
export const maxQuantity = (type: EventTicketType): number => Math.max(0, Math.min(type.max_per_order, type.remaining));

/** Limite l'entrée de l'utilisateur à une quantité entière valide (1 au minimum). */
export function clampQuantity(value: number, type: EventTicketType): number {
  const max = Math.max(1, maxQuantity(type));
  if (!Number.isFinite(value)) return 1;
  return Math.min(max, Math.max(1, Math.trunc(value)));
}

/** Montant à AFFICHER (prix unitaire × quantité). Jamais envoyé : le serveur recalcule et refuse un montant reçu. */
export function displayTotal(type: Pick<EventTicketType, "price">, quantity: number): string {
  const cents = Math.round(Number.parseFloat(type.price) * 100) * quantity;
  return (cents / 100).toFixed(2);
}

/** Tant que la commande attend le serveur : lecture périodique. Aucun état « payé » n'est déduit côté client. */
export const orderNeedsPolling = (order: Pick<EventOrder, "status"> | undefined): boolean => order?.status === "PENDING_PAYMENT";

export const isOrderFinal = (status: EventOrderStatus): boolean => status !== "PENDING_PAYMENT";

/** Date limite de réservation dépassée (information seulement : c'est le serveur qui expire la commande). */
export const reservationElapsed = (order: Pick<EventOrder, "reserved_until">, now: number = Date.now()): boolean =>
  !!order.reserved_until && new Date(order.reserved_until).getTime() <= now;

export const isEventOnSale = (status: EventStatus): boolean => status === "PUBLISHED" || status === "POSTPONED";

/** Événement terminé : il ne s'annule plus et, s'il était en ligne, ne se restaure plus. */
export const hasEnded = (event: Pick<EventCard, "ends_at">, now: number = Date.now()): boolean => new Date(event.ends_at).getTime() <= now;

/** Billet à présenter à l'entrée : valide et muni de son jeton. */
export const showsQr = (ticket: Pick<Ticket, "status" | "qr_token">): boolean => ticket.status === "VALID" && !!ticket.qr_token;

/** Prix à partir de : « Gratuit » ou la liste des prix d'entrée. */
export function priceFromLabels(card: Pick<EventCard, "is_free" | "price_from">, format: (amount: string, currency: "USD" | "CDF") => string): string[] {
  if (card.is_free || card.price_from.length === 0) return [];
  return card.price_from.map((p) => format(p.amount, p.currency));
}

// --- Droits d'affichage (le serveur décide ; ceci masque seulement des boutons inutiles) ---

export type EventAction = "create" | "edit" | "cancel" | "delete" | "checkin" | "view";

const CAPABILITY: Record<EventAction, string> = {
  create: "event.publish",
  edit: "event.edit",
  cancel: "event.cancel",
  delete: "event.delete",
  checkin: "event.check_in",
  view: "event.view_internal",
};

/** Seuls les profils organisation et prestataire organisent des événements ; capacités inconnues : rien n'est masqué. */
export function canOrganize(active: Pick<ActiveContext, "type" | "capabilities" | "confirmed">, action: EventAction = "view"): boolean {
  if (active.type !== "ORGANIZATION" && active.type !== "PROVIDER") return false;
  return !active.confirmed || active.capabilities.includes(CAPABILITY[action]);
}

// --- Liens ---

export const eventPath = (id: string) => `/events/${id}`;

// --- Choix de billets conservé pendant l'inscription ou la connexion ---

/** Fiche avec le type et la quantité choisis, à passer à `next` pour y revenir après inscription ou connexion. */
export const ticketSelectionPath = (eventId: string, typeId: string, quantity: number): string =>
  `${eventPath(eventId)}?${new URLSearchParams({ type: typeId, qty: String(quantity) })}`;

const QUANTITY = /^\d{1,3}$/;

/**
 * Relit `?type=&qty=` : le type doit exister sur la fiche et être achetable, sinon tout est ignoré ; une quantité
 * illisible vaut 1, une quantité trop grande est ramenée au maximum. Ne sert qu'à préremplir : rien n'est acheté.
 */
export function readTicketSelection(params: URLSearchParams, types: EventTicketType[]): { typeId: string; quantity: number } {
  const type = types.find((t) => t.id === params.get("type") && isBuyable(t));
  if (!type) return { typeId: "", quantity: 1 };
  const raw = params.get("qty") ?? "";
  return { typeId: type.id, quantity: QUANTITY.test(raw) ? clampQuantity(Number(raw), type) : 1 };
}

/** Export « Ajouter à mon agenda » : fichier public servi par l'API. */
export const eventIcsUrl = (id: string): string => `${API_URL}events/${id}/ics/`;

// --- Erreurs ---

const EVENT_CODES = [
  "idempotency_key_required",
  "amount_not_accepted",
  "event_not_on_sale",
  "sales_closed",
  "sold_out",
  "ticket_limit_reached",
  "too_many_pending_orders",
  "idempotency_conflict",
  "ticketing_disabled",
  "payments_disabled",
  "organizer_context_required",
  "organizer_not_public",
  "event_not_editable",
  "event_not_publishable",
  "event_not_postponable",
  "event_not_cancellable",
  "ticket_type_locked",
  "quota_below_committed",
  "ticket_type_limit_reached",
  "no_valid_ticket",
  "event_has_orders",
  "event_was_published",
  "event_not_in_trash",
  "event_ended",
  "confirmation_required",
  "event_staff_not_supported",
  "not_found",
] as const;

/**
 * Texte français d'un refus, d'après le code d'erreur et non le `detail` du serveur. `action` : l'annulation refusée dit qui
 * peut la faire, car un éditeur a le droit d'annuler tant qu'aucun billet n'est émis.
 */
export function describeEventError(error: unknown, action?: EventAction): string {
  const t = i18n.t.bind(i18n);
  if (isNetworkError(error)) return t("events.errors.network");
  const code = apiErrorCode(error);
  if (code === "DENY_PERMISSION") return t(action === "cancel" ? "events.errors.cancelPermission" : "events.errors.permission");
  if (code === "DENY_SECURITY") return t("events.errors.restricted");
  const known = EVENT_CODES.find((c) => c === code);
  if (known) {
    const remaining = (error as { response?: { data?: { remaining?: unknown } } } | null)?.response?.data?.remaining;
    return t(`events.errors.${known}`, { count: typeof remaining === "number" ? remaining : 0 });
  }
  const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data;
  if (data && typeof data === "object" && ("payment" in data || "quantity" in data)) return describeBillingError(error);
  return describeApiError(error);
}

// --- Contrôle des entrées ---

export type CheckInOutcome =
  | { kind: "accepted"; code: string; ticketType: string; checkedInAt: string }
  | { kind: "already_used"; code: string; ticketType: string; firstScannedAt: string }
  | { kind: "cancelled"; code: string; ticketType: string }
  | { kind: "invalid" }
  | { kind: "not_open"; opensAt: string }
  | { kind: "access_lost" }
  | { kind: "feature_off" }
  | { kind: "network" }
  | { kind: "error"; message: string };

/** Le serveur ne reconnaît plus le droit de contrôle : 404, ou 403 `DENY_*`. Une fonction coupée (403) n'en est pas un. */
export function isCheckInAccessLost(error: unknown): boolean {
  const status = httpStatus(error);
  return status === 404 || (status === 403 && isDenyCode(apiErrorCode(error)));
}

/** Refus communs au contrôle et à la vérification, qui ne disent rien du billet. */
function checkInRefusal(error: unknown): { kind: "access_lost" } | { kind: "feature_off" } | { kind: "network" } | null {
  if (isNetworkError(error)) return { kind: "network" };
  if (apiErrorCode(error) === "feature_disabled") return { kind: "feature_off" };
  return isCheckInAccessLost(error) ? { kind: "access_lost" } : null;
}

/** Résultat d'un contrôle d'après la réponse du serveur : le front ne décide jamais seul qu'une entrée est valide. */
export function classifyCheckIn(response: unknown, error?: unknown): CheckInOutcome {
  if (error === undefined) {
    const body = response as { result?: string; ticket?: { code?: string; ticket_type?: string; checked_in_at?: string } } | null;
    if (body?.result === "accepted" && body.ticket) {
      return { kind: "accepted", code: body.ticket.code ?? "", ticketType: body.ticket.ticket_type ?? "", checkedInAt: body.ticket.checked_in_at ?? "" };
    }
    return { kind: "invalid" };
  }
  const data = (error as { response?: { data?: Record<string, unknown> } } | null)?.response?.data ?? {};
  const str = (v: unknown) => (typeof v === "string" ? v : "");
  const refusal = checkInRefusal(error);
  if (refusal) return refusal;
  switch (apiErrorCode(error)) {
    case "check_in_not_open":
      return { kind: "not_open", opensAt: str(data.opens_at) };
    case "ticket_invalid":
      return { kind: "invalid" };
    case "ticket_already_used":
      return { kind: "already_used", code: str(data.ticket_code), ticketType: str(data.ticket_type), firstScannedAt: str(data.first_scanned_at) };
    case "ticket_cancelled":
      return { kind: "cancelled", code: str(data.ticket_code), ticketType: str(data.ticket_type) };
    default:
      return { kind: "error", message: describeEventError(error) };
  }
}

export type VerificationOutcome =
  | { kind: "authentic"; ticketType: string; eventStatus: string }
  | { kind: "used"; ticketType: string; usedAt: string; eventStatus: string }
  | { kind: "cancelled"; ticketType: string; eventStatus: string }
  | { kind: "not_recognized" }
  | { kind: "rate_limited"; message: string; seconds?: number }
  | { kind: "access_lost" }
  | { kind: "feature_off" }
  | { kind: "network" }
  | { kind: "error"; message: string };

/** Résultat d'une vérification d'authenticité d'après la réponse du serveur (lecture seule). Tout statut inconnu = non reconnu. */
export function classifyVerification(response: unknown, error?: unknown): VerificationOutcome {
  if (error !== undefined) {
    if (isRateLimited(error)) return { kind: "rate_limited", message: rateLimitMessage(error), seconds: retryAfterSeconds(error) };
    // 404 : non autorisé ou événement inconnu, jamais un résultat sur le billet.
    return checkInRefusal(error) ?? { kind: "error", message: describeEventError(error) };
  }
  const body = response as { status?: string; ticket_type?: unknown; checked_in_at?: unknown; event_status?: unknown } | null;
  const str = (v: unknown) => (typeof v === "string" ? v : "");
  switch (body?.status) {
    case "authentic":
      return { kind: "authentic", ticketType: str(body.ticket_type), eventStatus: str(body.event_status) };
    case "used":
      return { kind: "used", ticketType: str(body.ticket_type), usedAt: str(body.checked_in_at), eventStatus: str(body.event_status) };
    case "cancelled":
      return { kind: "cancelled", ticketType: str(body.ticket_type), eventStatus: str(body.event_status) };
    default:
      return { kind: "not_recognized" };
  }
}

/** Le contenu d'un QR est limité en longueur côté serveur (120) : au-delà, on ne l'envoie pas. */
export const MAX_QR_LENGTH = 120;

/** Nettoie une saisie ou une lecture de caméra ; chaîne vide si elle ne peut pas être un jeton. */
export function cleanScannedToken(raw: string): string {
  const value = raw.trim();
  return value.length > 0 && value.length <= MAX_QR_LENGTH && /^[A-Za-z0-9._-]+$/.test(value) ? value : "";
}

// --- Types de billets (formulaire organisateur) ---

export interface TicketTypeDraft {
  name: string;
  description: string;
  price: string;
  currency: "USD" | "CDF";
  quota: string;
  maxPerOrder: string;
}

export type TicketTypeErrors = Partial<Record<"name" | "price" | "quota" | "maxPerOrder", string>>;

const PRICE = /^\d{1,8}(\.\d{1,2})?$/;
const INTEGER = /^\d{1,6}$/;

/** Prix saisi avec une virgule ou un point : forme canonique `10.00`, ou null si invalide. Un prix de 0 est un billet gratuit. */
export function normalizePrice(input: string): string | null {
  const value = input.trim().replace(",", ".");
  return PRICE.test(value) ? Number.parseFloat(value).toFixed(2) : null;
}

/** Longueur maximale du nom d'un type de billets : celle de l'API (`TicketTypeInput.name`). */
export const TICKET_TYPE_NAME_MAX = 60;

export function validateTicketTypeDraft(draft: TicketTypeDraft): TicketTypeErrors {
  const errors: TicketTypeErrors = {};
  const name = draft.name.trim();
  if (name.length < 1 || name.length > TICKET_TYPE_NAME_MAX) errors.name = "name";
  if (normalizePrice(draft.price) === null) errors.price = "price";
  if (!INTEGER.test(draft.quota.trim()) || Number(draft.quota) < 1) errors.quota = "quota";
  if (draft.maxPerOrder.trim() && (!INTEGER.test(draft.maxPerOrder.trim()) || Number(draft.maxPerOrder) < 1)) errors.maxPerOrder = "maxPerOrder";
  return errors;
}

/** Corps de l'API. Le prix et la devise sont omis quand ils sont figés (première commande passée). */
export function ticketTypePayload(draft: TicketTypeDraft, priceLocked = false): Partial<TicketTypeBody> {
  return {
    name: draft.name.trim(),
    description: draft.description.trim(),
    ...(priceLocked ? {} : { price: normalizePrice(draft.price) ?? "0.00", currency: draft.currency }),
    quota: Number(draft.quota),
    ...(draft.maxPerOrder.trim() ? { max_per_order: Number(draft.maxPerOrder) } : {}),
  };
}

// --- Fenêtre du contrôle des entrées (ECA-06-S4) ---

export type CheckInWindow = "not_open" | "open" | "ended";

/** D'après l'horloge de l'appareil, qui peut être fausse : information seulement, le serveur tranche. */
export function checkInWindow(opensAt: string, endsAt: string, now: number = Date.now()): CheckInWindow {
  if (now < new Date(opensAt).getTime()) return "not_open";
  return now > new Date(endsAt).getTime() ? "ended" : "open";
}

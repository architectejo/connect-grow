import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { EventCard, EventTicketType } from "@/api/types";
import { isContextDependentQuery } from "./active-context";
import { isTicketingPrivateRequest } from "./cache-rules";
import { isContextScopedRequest } from "./context-header";
import { safeNext } from "./auth-paths";
import {
  buildMonthGrid,
  canOrganize,
  categoryOptions,
  classifyCheckIn,
  clampQuantity,
  cleanScannedToken,
  currentMonth,
  describeEventError,
  displayTotal,
  eventPayload,
  groupByDay,
  isBuyable,
  isCategoryParam,
  isFieldRefused,
  normalizePrice,
  orderNeedsPolling,
  readTicketSelection,
  shiftMonth,
  showsQr,
  ticketSelectionPath,
  toApiDateTime,
  toLocalInput,
  toRequestBody,
  validateEventDraft,
  validateTicketTypeDraft,
  withoutRefusedField,
} from "./events";

const draft = {
  title: "Concert de fin d'année",
  description: "Une grande soirée musicale.",
  cityId: "c1",
  communeId: "",
  venueName: "Salle Démo",
  address: "",
  startsAt: "2026-12-20T18:00",
  endsAt: "2026-12-20T22:00",
  categoryId: "",
};

const type = (over: Partial<EventTicketType> = {}): EventTicketType => ({
  id: "t1", name: "Standard", description: "", price: "10.00", currency: "USD", is_free: false, remaining: 97, sold_out: false,
  max_per_order: 5, sales_start: null, sales_end: null, on_sale: true, ...over,
});

describe("calendrier mensuel", () => {
  it("décale les mois, y compris autour de l'année", () => {
    expect(shiftMonth("2026-12", 1)).toBe("2027-01");
    expect(shiftMonth("2026-01", -1)).toBe("2025-12");
    expect(shiftMonth("2026-05", 0)).toBe("2026-05");
  });

  it("construit une grille du lundi au dimanche (décembre 2026 commence un mardi)", () => {
    const grid = buildMonthGrid("2026-12");
    expect(grid.every((week) => week.length === 7)).toBe(true);
    expect(grid[0].slice(0, 3)).toEqual([null, "2026-12-01", "2026-12-02"]);
    expect(grid.flat().filter(Boolean)).toHaveLength(31);
    expect(grid.at(-1)?.at(-1)).toBeNull();
  });

  it("février bissextile : 29 jours", () => {
    expect(buildMonthGrid("2028-02").flat().filter(Boolean)).toHaveLength(29);
  });

  it("mois courant à l'heure de Kinshasa (UTC+1)", () => {
    expect(currentMonth(new Date("2026-12-31T23:30:00Z"))).toBe("2027-01");
    expect(currentMonth(new Date("2026-12-15T10:00:00Z"))).toBe("2026-12");
  });

  it("regroupe par jour de Kinshasa", () => {
    const card = (id: string, starts_at: string) => ({ id, starts_at }) as EventCard;
    const groups = groupByDay([card("a", "2026-12-20T18:00:00+01:00"), card("b", "2026-12-20T20:00:00+01:00"), card("c", "2026-12-21T09:00:00+01:00")]);
    expect(groups.map((g) => [g.date, g.events.length])).toEqual([["2026-12-20", 2], ["2026-12-21", 1]]);
  });
});

describe("dates des formulaires", () => {
  it("convertit la saisie locale en instant avec décalage de Kinshasa, et inversement", () => {
    expect(toApiDateTime("2026-12-20T18:00")).toBe("2026-12-20T18:00:00+01:00");
    expect(toApiDateTime("2026-12-20")).toBe("");
    expect(toLocalInput("2026-12-20T17:00:00Z")).toBe("2026-12-20T18:00");
    expect(toLocalInput(null)).toBe("");
  });
});

describe("validation du formulaire d'événement", () => {
  it("accepte un brouillon complet", () => {
    expect(validateEventDraft(draft)).toEqual({});
  });
  it("refuse les bornes du contrat", () => {
    const errors = validateEventDraft({ ...draft, title: "abc", description: "court", cityId: "", venueName: " " });
    expect(Object.keys(errors).sort()).toEqual(["cityId", "description", "title", "venueName"]);
  });
  it("refuse une fin avant le début, ignore les dates quand elles sont figées", () => {
    expect(validateEventDraft({ ...draft, endsAt: "2026-12-20T17:00" }).endsAt).toBe("endsBeforeStart");
    expect(validateEventDraft({ ...draft, startsAt: "", endsAt: "" }, true)).toEqual({});
  });
  it("n'envoie ni dates ni ville après publication", () => {
    const body = eventPayload(draft, null, true);
    expect(body).not.toHaveProperty("starts_at");
    expect(body).not.toHaveProperty("city_id");
    expect(eventPayload(draft, null)).toMatchObject({ starts_at: "2026-12-20T18:00:00+01:00", city_id: "c1" });
  });
  it("JSON sans image, multipart avec image", () => {
    expect(toRequestBody(eventPayload(draft, null))).not.toBeInstanceOf(FormData);
    const file = new File(["x"], "a.png", { type: "image/png" });
    const form = toRequestBody(eventPayload(draft, file)) as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect(form.get("title")).toBe(draft.title);
    expect(form.get("image")).toBeInstanceOf(File);
  });
});

describe("catégorie (ECA-06-S1)", () => {
  const CULTURE = { id: "k1", name: "Culture & divertissement", slug: "culture-divertissement", description: "" };
  const SPORT = { id: "k2", name: "Sport & fitness", slug: "sport-fitness", description: "" };
  const refusal = (data: unknown, status = 400) => ({ response: { status, data } });

  it("facultative dans un brouillon ; envoyée telle quelle, y compris après publication et avec une image", () => {
    expect(validateEventDraft(draft)).toEqual({});
    expect(eventPayload(draft, null)).toMatchObject({ category_id: null });
    expect(eventPayload({ ...draft, categoryId: "k1" }, null, true)).toMatchObject({ category_id: "k1" });
    const file = new File(["x"], "a.png", { type: "image/png" });
    expect((toRequestBody(eventPayload({ ...draft, categoryId: "k1" }, file)) as FormData).get("category_id")).toBe("k1");
    expect((toRequestBody(eventPayload(draft, file)) as FormData).get("category_id")).toBe("");
  });

  it("propose les catégories actives, plus celle de l'événement si elle a été désactivée, sans doublon", () => {
    const old = { id: "k9", name: "Ancienne", slug: "ancienne" };
    expect(categoryOptions([CULTURE, SPORT])).toEqual([CULTURE, SPORT]);
    expect(categoryOptions([CULTURE, SPORT], old)).toEqual([CULTURE, SPORT, old]);
    expect(categoryOptions([CULTURE, SPORT], { id: "k1", name: "Culture", slug: "culture" })).toEqual([CULTURE, SPORT]);
    expect(categoryOptions([], null)).toEqual([]);
  });

  it("reconnaît la catégorie de l'adresse par slug ou identifiant, sans tenir compte de la casse", () => {
    for (const value of ["sport-fitness", "SPORT-Fitness", "k2", "K2"]) expect(isCategoryParam(SPORT, value)).toBe(true);
    for (const value of ["", "sport", "k1"]) expect(isCategoryParam(SPORT, value)).toBe(false);
    expect(isCategoryParam(null, "k2")).toBe(false);
  });

  it("reconnaît un champ refusé, et garde le reste du refus", () => {
    const both = refusal({ category_id: ["Catégorie inconnue."], title: ["Trop court."] });
    expect(isFieldRefused(both, "category_id")).toBe(true);
    expect(withoutRefusedField(both, "category_id")).toEqual(refusal({ title: ["Trop court."] }));
    expect(withoutRefusedField(refusal({ category_id: ["Catégorie inconnue."] }), "category_id")).toBeNull();
    for (const other of [null, undefined, new Error("réseau"), refusal("<html>"), refusal({ category_id: ["x"] }, 500), refusal({ title: ["x"] })]) {
      expect(isFieldRefused(other, "category_id")).toBe(false);
      expect(withoutRefusedField(other, "category_id")).toBe(other);
    }
  });
});

describe("types de billets (organisateur)", () => {
  it("normalise le prix (virgule, centimes)", () => {
    expect(normalizePrice("12,5")).toBe("12.50");
    expect(normalizePrice("0")).toBe("0.00");
    expect(normalizePrice("abc")).toBeNull();
    expect(normalizePrice("-3")).toBeNull();
  });
  it("valide nom, prix, places", () => {
    const ok = { name: "VIP", description: "", price: "25", currency: "USD" as const, quota: "50", maxPerOrder: "" };
    expect(validateTicketTypeDraft(ok)).toEqual({});
    expect(Object.keys(validateTicketTypeDraft({ ...ok, name: "", price: "x", quota: "0", maxPerOrder: "-1" })).sort()).toEqual(["maxPerOrder", "name", "price", "quota"]);
  });
  it("limite le nom d'un type de billets à 60 caractères, comme l'API", () => {
    const named = (name: string) => validateTicketTypeDraft({ name, description: "", price: "0", currency: "USD", quota: "10", maxPerOrder: "" });
    expect(named(` ${"a".repeat(60)} `)).toEqual({});
    expect(named("a".repeat(61))).toEqual({ name: "name" });
  });
});

describe("achat de billets", () => {
  it("un type est achetable s'il est en vente et non complet", () => {
    expect(isBuyable(type())).toBe(true);
    expect(isBuyable(type({ sold_out: true, remaining: 0 }))).toBe(false);
    expect(isBuyable(type({ on_sale: false }))).toBe(false);
  });
  it("borne la quantité aux places restantes et au maximum par commande", () => {
    expect(clampQuantity(99, type())).toBe(5);
    expect(clampQuantity(3, type({ remaining: 2 }))).toBe(2);
    expect(clampQuantity(0, type())).toBe(1);
    expect(clampQuantity(Number.NaN, type())).toBe(1);
  });
  it("calcule le total affiché sans erreur d'arrondi", () => {
    expect(displayTotal({ price: "10.10" }, 3)).toBe("30.30");
    expect(displayTotal({ price: "0.00" }, 4)).toBe("0.00");
  });
  it("ne suit que les commandes en attente de paiement (jamais « payé » côté client)", () => {
    expect(orderNeedsPolling({ status: "PENDING_PAYMENT" })).toBe(true);
    for (const status of ["CONFIRMED", "CANCELLED", "EXPIRED"] as const) expect(orderNeedsPolling({ status })).toBe(false);
    expect(orderNeedsPolling(undefined)).toBe(false);
  });
  it("le QR n'est montré que pour un billet valide muni de son jeton", () => {
    expect(showsQr({ status: "VALID", qr_token: "CPT1.a.b" })).toBe(true);
    expect(showsQr({ status: "USED", qr_token: "CPT1.a.b" })).toBe(false);
    expect(showsQr({ status: "CANCELLED", qr_token: null })).toBe(false);
  });
});

describe("droits d'affichage de l'espace organisateur", () => {
  const ACTIONS = ["view", "create", "edit", "cancel", "checkin"] as const;
  const ctx = (type: "USER" | "ORGANIZATION" | "PROVIDER", capabilities: string[] = [], confirmed = true) => ({ type, capabilities, confirmed });
  it("réservé aux profils organisation et prestataire", () => {
    expect(canOrganize(ctx("USER"))).toBe(false);
    expect(canOrganize(ctx("ORGANIZATION", ["event.view_internal"]))).toBe(true);
    expect(canOrganize(ctx("PROVIDER", [], false))).toBe(true);
  });
  it("profil personnel : les cinq actions refusées, même avec toutes les capacités `event.*` (le serveur les lui donne)", () => {
    const all = ["event.view_internal", "event.publish", "event.edit", "event.cancel", "event.check_in"];
    expect(ACTIONS.filter((action) => canOrganize(ctx("USER", all), action))).toEqual([]);
    expect(ACTIONS.filter((action) => canOrganize(ctx("ORGANIZATION", all), action))).toEqual([...ACTIONS]);
  });
  it("suit les capacités confirmées, ne masque rien tant qu'elles sont inconnues", () => {
    expect(canOrganize(ctx("ORGANIZATION", ["event.view_internal"]), "create")).toBe(false);
    expect(canOrganize(ctx("ORGANIZATION", ["event.publish"]), "create")).toBe(true);
    expect(canOrganize(ctx("ORGANIZATION", [], false), "checkin")).toBe(true);
  });
  it("chaque action suit sa propre capacité `event.*`, contrôle et annulation séparés (ECA-06-S3)", () => {
    const granted = (capability: string) => ACTIONS.filter((action) => canOrganize(ctx("ORGANIZATION", [capability]), action));
    expect(granted("event.view_internal")).toEqual(["view"]);
    expect(granted("event.publish")).toEqual(["create"]);
    expect(granted("event.edit")).toEqual(["edit"]);
    expect(granted("event.cancel")).toEqual(["cancel"]);
    expect(granted("event.check_in")).toEqual(["checkin"]);
  });
  it("les capacités d'offres n'ouvrent plus rien sur les événements (ECA-06-S3)", () => {
    const offers = ["offer.view_internal", "offer.publish", "offer.edit", "offer.delete"];
    for (const type of ["ORGANIZATION", "PROVIDER"] as const) expect(ACTIONS.filter((action) => canOrganize(ctx(type, offers), action))).toEqual([]);
  });
});

describe("contrôle des entrées", () => {
  const apiError = (status: number, data: Record<string, unknown>) => ({ isAxiosError: true, response: { status, data, headers: {} } });
  it("accepte seulement sur « accepted »", () => {
    expect(classifyCheckIn({ result: "accepted", ticket: { code: "TKT-1", ticket_type: "Standard", status: "USED", checked_in_at: "2026-12-20T18:05:00+01:00" } })).toMatchObject({ kind: "accepted", code: "TKT-1" });
    expect(classifyCheckIn({})).toEqual({ kind: "invalid" });
  });
  it("distingue invalide, déjà utilisé (heure du premier scan) et annulé", () => {
    expect(classifyCheckIn(undefined, apiError(400, { code: "ticket_invalid" }))).toEqual({ kind: "invalid" });
    expect(classifyCheckIn(undefined, apiError(409, { code: "ticket_already_used", first_scanned_at: "2026-12-20T18:05:00+01:00", ticket_code: "TKT-1", ticket_type: "VIP" }))).toEqual({
      kind: "already_used", code: "TKT-1", ticketType: "VIP", firstScannedAt: "2026-12-20T18:05:00+01:00",
    });
    expect(classifyCheckIn(undefined, apiError(409, { code: "ticket_cancelled", ticket_code: "TKT-2", ticket_type: "VIP" }))).toMatchObject({ kind: "cancelled", code: "TKT-2" });
  });
  it("une autre erreur (réseau, 403) n'est jamais présentée comme un billet valide ou invalide", () => {
    expect(classifyCheckIn(undefined, { isAxiosError: true })).toMatchObject({ kind: "error" });
    expect(classifyCheckIn(undefined, apiError(403, { code: "DENY_PERMISSION" }))).toMatchObject({ kind: "error" });
  });
  it("nettoie une saisie et refuse ce qui ne peut pas être un jeton", () => {
    expect(cleanScannedToken("  CPT1.abc.def_-  ")).toBe("CPT1.abc.def_-");
    expect(cleanScannedToken("")).toBe("");
    expect(cleanScannedToken("a b")).toBe("");
    expect(cleanScannedToken("x".repeat(121))).toBe("");
  });
});

describe("règles de cache et de profil", () => {
  const match = (path: string) => isTicketingPrivateRequest({ url: new URL(path, "http://localhost") });
  it("commandes, billets et espace organisateur : réseau seul", () => {
    expect(match("/api/v1/events/orders/")).toBe(true);
    expect(match("/api/v1/events/orders/abc/")).toBe(true);
    expect(match("/api/v1/events/tickets/")).toBe(true);
    expect(match("/api/v1/events/tickets/abc/pdf/")).toBe(true);
    expect(match("/api/v1/events/orders/abc/pdf/")).toBe(true);
    expect(match("/api/v1/events/manage/abc/check-in/")).toBe(true);
    expect(match("/api/events/tickets/")).toBe(true);
  });
  it("la liste, le calendrier et les fiches publiques n'en font pas partie", () => {
    expect(match("/api/v1/events/")).toBe(false);
    expect(match("/api/v1/events/calendar/")).toBe(false);
    expect(match("/api/v1/events/abc/")).toBe(false);
    expect(match("/api/v1/events/abc/ics/")).toBe(false);
  });
  it("la configuration PWA la déclare en NetworkOnly avant les règles de cache", () => {
    const config = readFileSync(resolve(process.cwd(), "vite.config.ts"), "utf-8");
    const rule = config.search(/urlPattern:\s*isTicketingPrivateRequest,\s*handler:\s*"NetworkOnly"/);
    expect(rule).toBeGreaterThan(-1);
    expect(rule).toBeLessThan(config.indexOf('handler: "CacheFirst"'));
    expect(rule).toBeLessThan(config.indexOf('handler: "NetworkFirst"'));
  });
  it("seuls « mes événements », leur corbeille et la création portent le profil actif", () => {
    expect(isContextScopedRequest("get", "events/manage/")).toBe(true);
    expect(isContextScopedRequest("get", "events/manage/trash/")).toBe(true);
    for (const write of ["trash", "restore", "delete"]) expect(isContextScopedRequest("post", `events/manage/abc/${write}/`)).toBe(false);
    expect(isContextScopedRequest("post", "events/manage/")).toBe(true);
    expect(isContextScopedRequest("get", "events/manage/abc/")).toBe(false);
    expect(isContextScopedRequest("post", "events/manage/abc/check-in/")).toBe(false);
    expect(isContextScopedRequest("post", "events/abc/orders/")).toBe(false);
    expect(isContextScopedRequest("get", "events/tickets/")).toBe(false);
    expect(isContextScopedRequest("get", "events/tickets/abc/pdf/")).toBe(false);
  });
  it("l'espace organisateur suit le profil ; commandes et billets restent personnels", () => {
    expect(isContextDependentQuery(["events", "manage", "list", ""])).toBe(true);
    expect(isContextDependentQuery(["events", "tickets", "VALID"])).toBe(false);
    expect(isContextDependentQuery(["events", "list", {}])).toBe(false);
  });
});

describe("choix de billets conservé (inscription ou connexion)", () => {
  const type = (over: Partial<EventTicketType> = {}) =>
    ({ id: "t1", max_per_order: 5, remaining: 3, on_sale: true, sold_out: false, ...over }) as EventTicketType;
  const read = (query: string, types = [type()]) => readTicketSelection(new URLSearchParams(query), types);

  it("chemin de retour sûr", () => {
    const path = ticketSelectionPath("e1", "t1", 2);
    expect(path).toBe("/events/e1?type=t1&qty=2");
    expect(safeNext(path)).toBe(path);
  });
  it("reprend le type et borne la quantité", () => {
    expect(read("type=t1&qty=2")).toEqual({ typeId: "t1", quantity: 2 });
    expect(read("type=t1&qty=99")).toEqual({ typeId: "t1", quantity: 3 });
    expect(read("type=t1&qty=0")).toEqual({ typeId: "t1", quantity: 1 });
  });
  it("ignore les paramètres invalides ou un type non achetable", () => {
    for (const qty of ["-2", "2.5", "1e2", "abc", ""]) expect(read(`type=t1&qty=${qty}`).quantity).toBe(1);
    expect(read("type=autre&qty=2")).toEqual({ typeId: "", quantity: 1 });
    expect(read("qty=2")).toEqual({ typeId: "", quantity: 1 });
    expect(read("type=t1&qty=2", [type({ sold_out: true })])).toEqual({ typeId: "", quantity: 1 });
  });
});

describe("refus de la corbeille (ECA-06-S7)", () => {
  it.each([
    [409, "event_has_orders", /commandes.*ne peut pas être supprimé/],
    [409, "event_was_published", /reste dans la corbeille jusqu'à sa suppression automatique/],
    [409, "event_not_in_trash", /n'est plus dans la corbeille/],
    [409, "event_ended", /terminé/],
    [400, "confirmation_required", /Confirmez la suppression définitive/],
  ])("%i %s : texte français propre aux événements, jamais le détail du serveur", (status, code, text) => {
    const message = describeEventError({ isAxiosError: true, response: { status, data: { detail: "Détail du serveur", code }, headers: {} } });
    expect(message).toMatch(text);
    expect(message).not.toMatch(/Détail du serveur|mot de passe/);
  });
});

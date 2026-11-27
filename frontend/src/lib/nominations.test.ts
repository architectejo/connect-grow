import { AxiosError, type AxiosResponse } from "axios";
import { describe, expect, it } from "vitest";
import "@/i18n";
import type { PrimaryAdminNomination } from "@/api/types";
import fr from "@/i18n/locales/fr";
import {
  FALLBACK_ROLES,
  classifyCreateNominationError,
  classifyNominationActionError,
  hasOpenTransfer,
  isOpenNomination,
  openNominationTargets,
  splitNominations,
} from "./nominations";

const failure = (status: number, data: unknown = {}, headers: Record<string, string> = {}) =>
  new AxiosError(`HTTP ${status}`, String(status), undefined, null, { status, data, headers } as unknown as AxiosResponse);
const coded = (status: number, code: string) => failure(status, { detail: "Message serveur à ne pas afficher", code });
const noResponse = () => new AxiosError("Network Error", "ERR_NETWORK");

const make = (n: number, extra: Partial<PrimaryAdminNomination> = {}): PrimaryAdminNomination => ({
  nomination_id: `00000000-0000-4000-8000-00000000010${n}`,
  kind: "PROMOTE",
  status: "PENDING_ACCEPTANCE",
  target: { membership_id: `00000000-0000-4000-8000-00000000000${n}`, display_name: `Personne ${n}` },
  initiated_by_display_name: "Paul M.",
  initiator_new_role: null,
  requires_review: false,
  created_at: "2026-11-27T08:00:00Z",
  expires_at: "2026-12-04T08:00:00Z",
  decided_at: null,
  is_target_me: false,
  is_mine: false,
  can_cancel: false,
  ...extra,
});

describe("listes de nominations", () => {
  it("seuls PENDING_ACCEPTANCE et PENDING_REVIEW sont ouverts (aucun historique en V1)", () => {
    expect(isOpenNomination({ status: "PENDING_ACCEPTANCE" })).toBe(true);
    expect(isOpenNomination({ status: "PENDING_REVIEW" })).toBe(true);
    for (const status of ["COMPLETED", "DECLINED", "CANCELLED", "REJECTED", "EXPIRED", "VOID"] as const) expect(isOpenNomination({ status })).toBe(false);
  });

  it("cibles des nominations ouvertes (badge « Proposé(e) ») ; une nomination close ne compte pas", () => {
    const targets = openNominationTargets([make(1), make(2, { status: "PENDING_REVIEW" }), make(3, { status: "EXPIRED" })]);
    expect([...targets]).toEqual([make(1).target.membership_id, make(2).target.membership_id]);
  });

  it("un remplacement ouvert désactive « Me remplacer » ; un remplacement clos non", () => {
    expect(hasOpenTransfer([make(1)])).toBe(false);
    expect(hasOpenTransfer([make(1, { kind: "TRANSFER", initiator_new_role: "ADMIN" })])).toBe(true);
    expect(hasOpenTransfer([make(1, { kind: "TRANSFER", status: "CANCELLED" })])).toBe(false);
  });

  it("groupes de « À traiter » : celles qui me visent d'abord, puis les autres, dans l'ordre du serveur", () => {
    const list = [make(1), make(2, { is_target_me: true }), make(3), make(4, { status: "VOID", is_target_me: true })];
    const { forMe, others } = splitNominations(list);
    expect(forMe.map((n) => n.target.display_name)).toEqual(["Personne 2"]);
    expect(others.map((n) => n.target.display_name)).toEqual(["Personne 1", "Personne 3"]);
  });

  it("rôles de repli d'un remplacement : Administrateur, Éditeur, Analyste, Membre ; jamais Administrateur principal", () => {
    expect(FALLBACK_ROLES).toEqual(["ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
  });
});

describe("classifyCreateNominationError (spec D2 §6.4)", () => {
  it.each([
    ["403 reauthentication_failed", coded(403, "reauthentication_failed"), { kind: "reauth", message: fr.errors.code.reauthentication_failed }],
    ["409 nomination_already_open", coded(409, "nomination_already_open"), { kind: "alreadyOpen", message: fr.errors.code.nomination_already_open }],
    ["400 invalid_nomination", coded(400, "invalid_nomination"), { kind: "gone", message: fr.errors.code.invalid_nomination }],
    ["404 member_not_found", coded(404, "member_not_found"), { kind: "gone", message: fr.team.alreadyGone }],
    ["400 user_unavailable", coded(400, "user_unavailable"), { kind: "form", message: fr.team.nominate.unavailable }],
    ["403 DENY_PERMISSION", coded(403, "DENY_PERMISSION"), { kind: "denied", message: fr.team.nominate.denied }],
    ["400 confirmation_required", coded(400, "confirmation_required"), { kind: "form", message: fr.errors.generic }],
    ["400 password_required", coded(400, "password_required"), { kind: "form", message: fr.errors.generic }],
    ["400 {kind}", failure(400, { kind: ["Choix invalide."] }), { kind: "form", message: fr.errors.generic }],
    ["400 {my_new_role}", failure(400, { my_new_role: ["Choix invalide."] }), { kind: "form", message: fr.errors.generic }],
    ["réseau coupé", noResponse(), { kind: "network", message: fr.team.nominate.network }],
    ["403 DENY_SECURITY", coded(403, "DENY_SECURITY"), { kind: "form", message: fr.errors.deny.SECURITY.action }],
    ["403 DENY_OBJECT_STATE", coded(403, "DENY_OBJECT_STATE"), { kind: "form", message: fr.errors.deny.OBJECT_STATE.action }],
  ])("%s", (_label, error, expected) => {
    expect(classifyCreateNominationError(error)).toEqual(expected);
  });

  it("429 : délai lu dans Retry-After", () => {
    expect(classifyCreateNominationError(failure(429, {}, { "retry-after": "120" }))).toEqual({ kind: "rate", message: fr.team.retryLater, retryAfter: 120 });
  });

  it("403 DENY_RELATION : fermeture avec le texte de refus existant", () => {
    expect(classifyCreateNominationError(coded(403, "DENY_RELATION"))).toMatchObject({ kind: "denied" });
  });
});

describe("classifyNominationActionError (spec D2 §10)", () => {
  it.each(["accept", "decline", "cancel"] as const)("%s : 404 nomination_not_found et 409 nomination_not_pending → « n'est plus en attente »", (action) => {
    expect(classifyNominationActionError(coded(404, "nomination_not_found"), action)).toEqual({ kind: "gone", message: fr.nomination.gone });
    expect(classifyNominationActionError(coded(409, "nomination_not_pending"), action)).toEqual({ kind: "gone", message: fr.nomination.gone });
  });

  it("accepter : last_owner et last_effective_owner → la nomination reste ouverte", () => {
    expect(classifyNominationActionError(coded(409, "last_owner"), "accept")).toEqual({ kind: "form", message: fr.nomination.accept.invariant });
    expect(classifyNominationActionError(coded(409, "last_effective_owner"), "accept")).toEqual({ kind: "form", message: fr.nomination.accept.invariant });
  });

  it("annuler : 403 DENY_PERMISSION → « Vous ne pouvez plus annuler cette nomination. »", () => {
    expect(classifyNominationActionError(coded(403, "DENY_PERMISSION"), "cancel")).toEqual({ kind: "denied", message: fr.nomination.cancel.denied });
  });

  it("réseau : réponse → « Rechargez la page » ; annulation → connexion perdue", () => {
    expect(classifyNominationActionError(noResponse(), "accept")).toEqual({ kind: "form", message: fr.nomination.network });
    expect(classifyNominationActionError(noResponse(), "decline")).toEqual({ kind: "form", message: fr.nomination.network });
    expect(classifyNominationActionError(noResponse(), "cancel")).toEqual({ kind: "form", message: fr.team.networkLost });
  });

  it("429, confirmation_required, DENY_SECURITY, DENY_OBJECT_STATE", () => {
    expect(classifyNominationActionError(failure(429, {}, { "retry-after": "30" }), "accept")).toEqual({ kind: "rate", message: fr.team.retryLater, retryAfter: 30 });
    expect(classifyNominationActionError(coded(400, "confirmation_required"), "accept")).toEqual({ kind: "form", message: fr.errors.generic });
    expect(classifyNominationActionError(coded(403, "DENY_SECURITY"), "decline")).toEqual({ kind: "form", message: fr.errors.deny.SECURITY.action });
    expect(classifyNominationActionError(coded(403, "DENY_OBJECT_STATE"), "accept")).toEqual({ kind: "form", message: fr.errors.deny.OBJECT_STATE.action });
  });
});

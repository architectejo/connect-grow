import { describe, expect, it } from "vitest";
import "@/i18n";
import { isCacheableApiContent, isTicketingPrivateRequest } from "@/lib/cache-rules";
import { canSeeStaffPanel, classifyStaffRefusal, controlsByRole, isStaffAssignBlocked } from "@/lib/event-staff";
import { checkInWindow, classifyCheckIn, classifyVerification, isCheckInAccessLost } from "@/lib/events";

const apiError = (status: number, data: Record<string, unknown> = {}) => ({ isAxiosError: true, response: { status, data, headers: {} } });
const network = { isAxiosError: true };

const actor = (over = {}) => ({ type: "ORGANIZATION" as const, id: "o1", confirmed: true, capabilities: ["event.manage_staff"], restrictedCapabilities: [], ...over });
const event = (over = {}) => ({ status: "PUBLISHED" as const, organizer: { type: "ORGANIZATION" as const, id: "o1", display_name: "Démo", photo: null }, ...over });

describe("équipe de contrôle : visibilité du panneau", () => {
  it("demande la capacité, la même organisation et un profil confirmé", () => {
    expect(canSeeStaffPanel(actor(), event())).toBe(true);
    expect(canSeeStaffPanel(actor({ confirmed: false }), event())).toBe(false);
    expect(canSeeStaffPanel(actor({ capabilities: [] }), event())).toBe(false);
    expect(canSeeStaffPanel(actor({ id: "o2" }), event())).toBe(false);
    expect(canSeeStaffPanel(actor(), event({ status: "CANCELLED" }))).toBe(false);
    expect(canSeeStaffPanel(actor(), event({ organizer: { type: "PROVIDER", id: "o1", display_name: "P", photo: null } }))).toBe(false);
  });

  it("reste visible quand une mesure retire seulement l'ajout", () => {
    const blocked = actor({ capabilities: [], restrictedCapabilities: ["event.manage_staff"] });
    expect(canSeeStaffPanel(blocked, event())).toBe(true);
    expect(isStaffAssignBlocked(blocked)).toBe(true);
    expect(isStaffAssignBlocked(actor())).toBe(false);
  });

  it("les éditeurs et administrateurs contrôlent par leur rôle", () => {
    expect((["OWNER", "ADMIN", "EDITOR", "ANALYST", "MEMBER"] as const).filter(controlsByRole)).toEqual(["OWNER", "ADMIN", "EDITOR"]);
  });
});

describe("équipe de contrôle : refus du serveur", () => {
  it("classe chaque refus", () => {
    expect(classifyStaffRefusal(apiError(400, { membership_id: ["Refusé."] }))).toEqual({ kind: "member" });
    expect(classifyStaffRefusal(apiError(403, { code: "DENY_PERMISSION" }))).toEqual({ kind: "permission" });
    expect(classifyStaffRefusal(apiError(403, { code: "DENY_RESTRICTION", measure: "TEAM_CHANGES_BLOCK" }))).toEqual({ kind: "restriction", measure: "TEAM_CHANGES_BLOCK" });
    expect(classifyStaffRefusal(apiError(404))).toEqual({ kind: "not_found" });
    expect(classifyStaffRefusal(apiError(409, { code: "event_not_editable" }))).toEqual({ kind: "event_closed" });
    expect(classifyStaffRefusal(apiError(429))).toMatchObject({ kind: "rate_limited" });
    expect(classifyStaffRefusal(network)).toEqual({ kind: "message", message: "Connexion perdue. Réessayez : une personne n'est jamais désignée deux fois." });
  });

  it("retrait coupé par le réseau : texte propre au retrait", () => {
    expect(classifyStaffRefusal(network, "remove")).toEqual({ kind: "message", message: "Connexion perdue. Réessayez : le retrait est sans danger s'il a déjà été fait." });
  });

  it("le plafond est celui du serveur ; sans lui, son message est repris", () => {
    expect(classifyStaffRefusal(apiError(409, { code: "event_staff_limit_reached", limit: 20 }))).toEqual({ kind: "limit", limit: 20 });
    expect(classifyStaffRefusal(apiError(409, { code: "event_staff_limit_reached", detail: "Plafond atteint." }))).toEqual({ kind: "message", message: "Plafond atteint." });
  });
});

describe("contrôle des entrées : classement des réponses", () => {
  it("une fonction coupée n'est pas un accès perdu", () => {
    const off = apiError(403, { code: "feature_disabled" });
    expect(isCheckInAccessLost(off)).toBe(false);
    expect(classifyCheckIn(undefined, off)).toEqual({ kind: "feature_off" });
    expect(classifyVerification(undefined, off)).toEqual({ kind: "feature_off" });
  });

  it("404 et refus DENY_* : accès perdu, au contrôle comme à la vérification", () => {
    for (const error of [apiError(404), apiError(403, { code: "DENY_SECURITY" })]) {
      expect(classifyCheckIn(undefined, error)).toEqual({ kind: "access_lost" });
      expect(classifyVerification(undefined, error)).toEqual({ kind: "access_lost" });
    }
  });

  it("contrôle pas encore ouvert et réseau coupé", () => {
    expect(classifyCheckIn(undefined, apiError(409, { code: "check_in_not_open", opens_at: "2026-12-20T16:00:00+01:00" }))).toEqual({
      kind: "not_open",
      opensAt: "2026-12-20T16:00:00+01:00",
    });
    expect(classifyVerification(undefined, network)).toEqual({ kind: "network" });
  });

  it("fenêtre du contrôle d'après l'horloge de l'appareil", () => {
    const at = (iso: string) => checkInWindow("2026-12-20T16:00:00+01:00", "2026-12-20T22:00:00+01:00", new Date(iso).getTime());
    expect(at("2026-12-20T15:59:00+01:00")).toBe("not_open");
    expect(at("2026-12-20T18:00:00+01:00")).toBe("open");
    expect(at("2026-12-20T22:01:00+01:00")).toBe("ended");
  });
});

describe("« Mes contrôles » : jamais en cache hors ligne", () => {
  it("réseau seul", () => {
    const url = new URL("http://localhost/api/v1/events/my-check-ins/");
    expect(isTicketingPrivateRequest({ url })).toBe(true);
    expect(isCacheableApiContent({ url, request: new Request(url) })).toBe(false);
  });
});

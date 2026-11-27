import { AxiosError, type AxiosResponse } from "axios";
import { describe, expect, it } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import { describeApiError } from "./api-errors";
import { ORGANIZATION_ROLES, assignableRoles, classifyTeamError, invitableRoles, isOwnersOnlyRow, memberActions, needsReauthentication, roleRequiresConfirmation, scopeLabel } from "./team";

const failure = (status: number, data: unknown = {}, headers: Record<string, string> = {}) =>
  new AxiosError(`HTTP ${status}`, String(status), undefined, null, { status, data, headers } as unknown as AxiosResponse);
const coded = (status: number, code: string) => failure(status, { detail: "Message serveur à ne pas afficher", code });
const noResponse = () => new AxiosError("Network Error", "ERR_NETWORK");

const MANAGE = ["org.view_internal", "org.manage_members", "org.manage_roles"];
const owner = { role: "OWNER" as const, capabilities: MANAGE };
const admin = { role: "ADMIN" as const, capabilities: MANAGE };
const editor = { role: "EDITOR" as const, capabilities: ["org.view_internal"] };

const M = (n: number) => `00000000-0000-4000-8000-00000000000${n}`;
const row = (role: (typeof ORGANIZATION_ROLES)[number], is_self = false, n = 2) => ({ role, is_self, membership_id: M(n) });

describe("memberActions : menu selon le rôle de l'acteur et de la cible (spec D2 §4.3)", () => {
  it("un administrateur principal : changer le rôle sur tous ; proposer et retirer sauf sur un administrateur principal", () => {
    expect(memberActions(owner, row("OWNER"))).toEqual(["changeRole"]);
    for (const role of ["ADMIN", "EDITOR", "ANALYST", "MEMBER"] as const) {
      expect(memberActions(owner, row(role))).toEqual(["changeRole", "nominate", "remove"]);
    }
  });
  it("« Proposer comme administrateur principal » masqué si une nomination ouverte vise déjà la personne", () => {
    const targets = new Set([M(2)]);
    expect(memberActions(owner, row("EDITOR", false, 2), targets)).toEqual(["changeRole", "remove"]);
    expect(memberActions(owner, row("EDITOR", false, 3), targets)).toEqual(["changeRole", "nominate", "remove"]);
  });
  it("aucune action « transfer » n'existe plus (route supprimée, contrat §7.2)", () => {
    for (const actor of [owner, admin]) for (const role of ORGANIZATION_ROLES) expect(memberActions(actor, row(role))).not.toContain("transfer");
  });
  it("jamais de menu sur sa propre ligne, quel que soit le rôle", () => {
    expect(memberActions(owner, row("OWNER", true))).toEqual([]);
    expect(memberActions(admin, row("ADMIN", true))).toEqual([]);
  });
  it("un administrateur : changer le rôle et retirer, jamais de proposition, rien sur un administrateur principal", () => {
    expect(memberActions(admin, row("EDITOR"))).toEqual(["changeRole", "remove"]);
    expect(memberActions(admin, row("MEMBER"))).toEqual(["changeRole", "remove"]);
    expect(memberActions(admin, row("ADMIN"))).toEqual(["changeRole", "remove"]);
    expect(memberActions(admin, row("OWNER"))).toEqual([]);
  });
  it("éditeur, analyste et membre : aucune action, sur aucun rôle", () => {
    for (const role of ORGANIZATION_ROLES) {
      expect(memberActions(editor, row(role))).toEqual([]);
      expect(memberActions({ role: "ANALYST", capabilities: [] }, row(role))).toEqual([]);
      // Capacités de MEMBER (contrat §7.1) : org.leave et org.view_internal seulement
      expect(memberActions({ role: "MEMBER", capabilities: ["org.leave", "org.view_internal"] }, row(role))).toEqual([]);
      expect(isOwnersOnlyRow({ role: "MEMBER", capabilities: [] }, { role, is_self: false })).toBe(false);
    }
  });
  it("suit les capacités : sans org.manage_roles, ni changement de rôle ni proposition", () => {
    const limited = { role: "OWNER" as const, capabilities: ["org.manage_members"] };
    expect(memberActions(limited, row("EDITOR"))).toEqual(["remove"]);
  });
  it("« Réservé aux administrateurs principaux » seulement pour un administrateur devant un administrateur principal", () => {
    expect(isOwnersOnlyRow(admin, { role: "OWNER", is_self: false })).toBe(true);
    expect(isOwnersOnlyRow(admin, { role: "EDITOR", is_self: false })).toBe(false);
    expect(isOwnersOnlyRow(owner, { role: "OWNER", is_self: false })).toBe(false);
  });
});

describe("rôles attribuables et ressaisie du mot de passe", () => {
  it("ordre des rôles : Membre en dernier (contrat §7.1)", () => {
    expect(ORGANIZATION_ROLES).toEqual(["OWNER", "ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
  });
  it("Administrateur principal n'est jamais attribuable par « Changer le rôle », quel que soit l'acteur (spec D2 §5.1)", () => {
    expect(assignableRoles("OWNER")).toEqual(["ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
    expect(assignableRoles("ADMIN")).toEqual(["ADMIN", "EDITOR", "ANALYST", "MEMBER"]);
    for (const role of ["EDITOR", "ANALYST", "MEMBER"] as const) expect(assignableRoles(role)).toEqual([]);
  });
  it("exigée seulement pour la rétrogradation d'un Administrateur principal (spec D2 §5.2)", () => {
    expect(needsReauthentication("ADMIN", "OWNER")).toBe(false);
    expect(needsReauthentication("OWNER", "ADMIN")).toBe(true);
    expect(needsReauthentication("ADMIN", "EDITOR")).toBe(false);
    expect(needsReauthentication("EDITOR", "ANALYST")).toBe(false);
    expect(needsReauthentication("OWNER", "OWNER")).toBe(false);
    expect(needsReauthentication("ANALYST", "MEMBER")).toBe(false);
    expect(needsReauthentication("OWNER", "MEMBER")).toBe(true);
  });
});

describe("scopeLabel : périmètre affiché, jamais choisi (spec D2 §2.4)", () => {
  const t = (key: string) => key;
  it("ORGANIZATION : « Toute l'organisation »", () => {
    expect(scopeLabel({ type: "ORGANIZATION" }, t)).toBe("scope.ORGANIZATION");
    expect(fr.scope.ORGANIZATION).toBe("Toute l'organisation");
  });
  it("toute autre valeur (inatteignable en V1) : « Périmètre limité », sans détail inventé", () => {
    expect(scopeLabel({ type: "CITY" }, t)).toBe("scope.limited");
    expect(scopeLabel({ type: "UNIT" }, t)).toBe("scope.limited");
    expect(fr.scope.limited).toBe("Périmètre limité");
  });
});

describe("textes des codes d'erreur d'équipe (describeApiError)", () => {
  it.each([
    ["last_effective_owner", 409, fr.errors.code.last_effective_owner],
    ["owner_must_be_demoted", 409, fr.errors.code.owner_must_be_demoted],
    ["reauthentication_failed", 403, fr.errors.code.reauthentication_failed],
    ["member_not_found", 404, fr.errors.code.member_not_found],
    ["user_unavailable", 400, fr.errors.code.user_unavailable],
    ["use_leave", 400, fr.errors.code.use_leave],
    ["confirmation_required", 400, fr.errors.code.confirmation_required],
    ["password_required", 400, fr.errors.code.password_required],
    ["use_primary_admin_nomination", 400, fr.errors.code.use_primary_admin_nomination],
    ["primary_admin_change_requires_verification", 409, fr.errors.code.primary_admin_change_requires_verification],
    ["invalid_nomination", 400, fr.errors.code.invalid_nomination],
    ["nomination_already_open", 409, fr.errors.code.nomination_already_open],
    ["nomination_not_found", 404, fr.nomination.gone],
    ["nomination_not_pending", 409, fr.nomination.gone],
  ])("%s : texte i18n, jamais le detail du serveur", (code, status, expected) => {
    const text = describeApiError(coded(status, code));
    expect(text).toBe(expected);
    expect(text).not.toContain("serveur");
  });
  it("last_owner en retrait ou rétrogradation : texte « au moins un administrateur principal »", () => {
    expect(describeApiError(coded(409, "last_owner"), { demote: true })).toBe(fr.errors.code.last_owner_demote);
  });
});

describe("classifyTeamError", () => {
  it("403 reauthentication_failed : erreur de champ mot de passe", () => {
    expect(classifyTeamError(coded(403, "reauthentication_failed"))).toEqual({ kind: "reauth", message: "Mot de passe incorrect." });
  });
  it("404 member_not_found : le membre n'est plus là", () => {
    expect(classifyTeamError(coded(404, "member_not_found"))).toMatchObject({ kind: "gone", message: fr.team.alreadyGone });
  });
  it("DENY_PERMISSION et DENY_RELATION : refus avec le texte « demandez à un administrateur principal »", () => {
    expect(classifyTeamError(coded(403, "DENY_PERMISSION"))).toEqual({ kind: "denied", message: fr.errors.deny.PERMISSION.org });
    expect(classifyTeamError(coded(403, "DENY_RELATION"))).toMatchObject({ kind: "denied" });
  });
  it("429 : bouton à désactiver, délai lu dans Retry-After", () => {
    expect(classifyTeamError(failure(429, {}, { "retry-after": "90" }))).toEqual({ kind: "rate", message: fr.team.retryLater, retryAfter: 90 });
    expect(classifyTeamError(failure(429))).toMatchObject({ kind: "rate", retryAfter: undefined });
  });
  it("réseau coupé : message de connexion perdue, rien n'est mis en file", () => {
    expect(classifyTeamError(noResponse())).toEqual({ kind: "form", message: fr.team.networkLost });
  });
  it("erreur de champ DRF sur le rôle", () => {
    expect(classifyTeamError(failure(400, { role: ["« X » n'est pas un choix valide."] }))).toMatchObject({ kind: "field", field: "role" });
    expect(classifyTeamError(failure(400, { my_new_role: ["Choix invalide."] }))).toMatchObject({ kind: "field", field: "my_new_role" });
  });
  it.each([
    ["last_owner", 409, fr.errors.code.last_owner_demote],
    ["last_effective_owner", 409, fr.errors.code.last_effective_owner],
    ["owner_must_be_demoted", 409, fr.errors.code.owner_must_be_demoted],
    ["user_unavailable", 400, fr.errors.code.user_unavailable],
    ["use_leave", 400, fr.errors.code.use_leave],
    ["confirmation_required", 400, fr.errors.code.confirmation_required],
    ["password_required", 400, fr.errors.code.password_required],
    ["use_primary_admin_nomination", 400, fr.errors.code.use_primary_admin_nomination],
  ])("%s : message dans la fenêtre", (code, status, message) => {
    expect(classifyTeamError(coded(status, code))).toEqual({ kind: "form", message });
  });
  it("409 primary_admin_change_requires_verification (D7) : issue dédiée, aucun texte de vérification de l'organisation", () => {
    const result = classifyTeamError(coded(409, "primary_admin_change_requires_verification"));
    expect(result).toEqual({ kind: "verification", message: fr.errors.code.primary_admin_change_requires_verification });
    expect(result.message).not.toMatch(/vérifiée|renforcée|garanti/i);
  });
  it("aucun code ni texte de transfert ne subsiste (route supprimée)", () => {
    expect((fr.errors.code as Record<string, string>).invalid_transfer).toBeUndefined();
    expect(Object.keys(fr.team).filter((key) => /^transfer|^promoteOwnerBody/.test(key))).toEqual([]);
  });
  it("textes finaux : « Proposez d'abord un autre administrateur principal », note des rôles, indication de « Changer le rôle »", () => {
    expect(fr.errors.code.last_effective_owner).toMatch(/Proposez d'abord un autre administrateur principal\.$/);
    expect(fr.team.lastOwnerSelfHint).toMatch(/Proposez d'abord un autre administrateur principal\.$/);
    expect(fr.team.rolesOwnerNote).toBe(
      "Le rôle Administrateur principal ne s'obtient jamais par invitation : un administrateur principal propose la personne, qui doit accepter.",
    );
    expect(fr.team.changeRoleNominateHint).toContain("« Proposer comme administrateur principal »");
  });
  it("DENY_SECURITY et DENY_OBJECT_STATE : textes existants, fenêtre conservée", () => {
    expect(classifyTeamError(coded(403, "DENY_SECURITY"))).toEqual({ kind: "form", message: fr.errors.deny.SECURITY.action });
    expect(classifyTeamError(coded(403, "DENY_OBJECT_STATE"))).toEqual({ kind: "form", message: fr.errors.deny.OBJECT_STATE.action });
  });
});

describe("invitableRoles (spec D2 §7.1, L1-01-F2bis)", () => {
  it("administrateur principal et administrateur : Membre, Analyste, Éditeur, Administrateur ; jamais Administrateur principal", () => {
    expect(invitableRoles("OWNER")).toEqual(["MEMBER", "ANALYST", "EDITOR", "ADMIN"]);
    expect(invitableRoles("ADMIN")).toEqual(["MEMBER", "ANALYST", "EDITOR", "ADMIN"]);
    for (const role of ORGANIZATION_ROLES) expect(invitableRoles(role)).not.toContain("OWNER");
  });
  it("éditeur, analyste, membre : aucun rôle (bouton Inviter absent)", () => {
    expect(invitableRoles("EDITOR")).toEqual([]);
    expect(invitableRoles("ANALYST")).toEqual([]);
    expect(invitableRoles("MEMBER")).toEqual([]);
  });
  it("seul Administrateur demande une confirmation par code", () => {
    expect(roleRequiresConfirmation("ADMIN")).toBe(true);
    for (const role of ["EDITOR", "ANALYST", "MEMBER"] as const) expect(roleRequiresConfirmation(role)).toBe(false);
  });
});

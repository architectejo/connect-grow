import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { jwt } from "@/test/jwt";
import { ACTIVE_CONTEXT_KEY, POST_DRAFT_KEY, API_CONTENT_CACHE, sameAccount, tokenAccount, tokenStorage } from "./tokens";

describe("tokenStorage.clear", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  it("supprime jetons, brouillon d'annonce et anciennes clés utilisateur", () => {
    tokenStorage.set("a", "r");
    localStorage.setItem(POST_DRAFT_KEY, "{}");
    localStorage.setItem("user_full_name", "X");
    localStorage.setItem("user_id", "1");
    localStorage.setItem("autre", "garde");
    tokenStorage.clear();
    expect(tokenStorage.getAccess()).toBeNull();
    expect(tokenStorage.getRefresh()).toBeNull();
    expect(localStorage.getItem(POST_DRAFT_KEY)).toBeNull();
    expect(localStorage.getItem("user_full_name")).toBeNull();
    expect(localStorage.getItem("user_id")).toBeNull();
    expect(localStorage.getItem("autre")).toBe("garde");
  });

  it("purge le cache PWA des annonces", () => {
    const del = vi.fn().mockResolvedValue(true);
    vi.stubGlobal("caches", { delete: del });
    tokenStorage.clear();
    expect(del).toHaveBeenCalledWith(API_CONTENT_CACHE);
  });

  it("purge tous les caches applicatifs (annonces, référentiels, photos)", () => {
    const del = vi.fn().mockResolvedValue(true);
    vi.stubGlobal("caches", { delete: del });
    tokenStorage.clear();
    expect(del.mock.calls.map((c) => c[0]).sort()).toEqual(["api-annonces", "api-annonces-v2", "api-referentiels", "photos"]);
  });

  it("ne plante pas si l'API Cache est indisponible", () => {
    vi.stubGlobal("caches", undefined);
    expect(() => tokenStorage.clear()).not.toThrow();
  });

  it("ne produit pas d'erreur non gérée si caches.delete rejette", async () => {
    const del = vi.fn().mockRejectedValue(new Error("refus"));
    vi.stubGlobal("caches", { delete: del });
    expect(() => tokenStorage.clear()).not.toThrow();
    await new Promise((r) => setTimeout(r, 0));
    expect(del).toHaveBeenCalled();
  });
});

describe("tokenAccount", () => {
  const token = (payload: unknown) => `x.${btoa(JSON.stringify(payload)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")}.x`;

  it("compte porteur du jeton : identique d'un jeton à l'autre pour un même compte", () => {
    expect(tokenAccount(token({ user_id: "8f1c", jti: "1" }))).toBe("8f1c");
    // Contenu dont l'encodage contient « - » et « _ »
    expect(tokenAccount(token({ jti: "???>>>~~~", user_id: 42 }))).toBe("42");
  });

  it("sans jeton : null ; jeton illisible ou sans compte : chaîne vide", () => {
    expect(tokenAccount(null)).toBeNull();
    expect(tokenAccount("")).toBeNull();
    expect(tokenAccount("illisible")).toBe("");
    expect(tokenAccount("a.b.c")).toBe("");
    expect(tokenAccount(token({ jti: "1" }))).toBe("");
  });
});

describe("sameAccount", () => {
  it("vrai pour deux jetons d'un même compte, faux pour deux comptes", () => {
    expect(sameAccount(jwt("A", 1), jwt("A", 2))).toBe(true);
    expect(sameAccount(jwt("A", 1), jwt("B", 1))).toBe(false);
  });

  it("faux dès qu'un jeton manque ou est illisible, même si les deux le sont", () => {
    expect(sameAccount("illisible-1", "illisible-2")).toBe(false);
    expect(sameAccount(jwt("A"), "illisible")).toBe(false);
    expect(sameAccount(null, null)).toBe(false);
    expect(sameAccount(jwt("A"), null)).toBe(false);
  });
});

describe("tokenStorage.clearSessionData", () => {
  it("retire les restes de la session sans toucher aux jetons", () => {
    localStorage.clear();
    tokenStorage.set("a", "r");
    localStorage.setItem(POST_DRAFT_KEY, "{}");
    localStorage.setItem(ACTIVE_CONTEXT_KEY, "{}");
    tokenStorage.clearSessionData();
    expect(localStorage.getItem(POST_DRAFT_KEY)).toBeNull();
    expect(localStorage.getItem(ACTIVE_CONTEXT_KEY)).toBeNull();
    expect(tokenStorage.getAccess()).toBe("a");
    expect(tokenStorage.getRefresh()).toBe("r");
  });
});

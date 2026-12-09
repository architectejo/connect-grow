import { describe, expect, it } from "vitest";
import { serverSellerShareUrl, serverShareUrl } from "./share";

const API = "https://api.example.cd/api/v1/";
const FALLBACK = "http://localhost:8080/post/1";

describe("URL d'aperçu serveur", () => {
  it.each(["offer", "event", "job", "campaign"] as const)("construit share/%s/<id>/", (kind) => {
    expect(serverShareUrl(kind, "abc", FALLBACK, API)).toBe(`https://api.example.cd/api/v1/share/${kind}/abc/`);
  });

  it("construit share/seller/<type>/<id>/ en minuscules", () => {
    expect(serverSellerShareUrl("ORGANIZATION", "7", FALLBACK, API)).toBe(
      "https://api.example.cd/api/v1/share/seller/organization/7/",
    );
  });

  it("ajoute la barre finale manquante de la base", () => {
    expect(serverShareUrl("offer", "1", FALLBACK, "https://api.example.cd/api/v1")).toBe(
      "https://api.example.cd/api/v1/share/offer/1/",
    );
  });

  it("se replie sur l'URL de la page si l'origine n'est pas absolue (proxy)", () => {
    expect(serverShareUrl("offer", "1", FALLBACK, "/api/v1/")).toBe(FALLBACK);
    expect(serverSellerShareUrl("user", "1", FALLBACK, "/api/v1/")).toBe(FALLBACK);
  });
});

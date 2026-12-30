import { describe, expect, it } from "vitest";
import "@/i18n";
import { offerPriceLabel } from "@/lib/post";
import { searchErrorMessage, searchRequestParams, toSearchPage } from "@/lib/search";
import { shareTargets, shareUrl } from "@/lib/share";

describe("paramètres de la recherche (DEMO-B §4)", () => {
  it("envoie toujours la page, et la devise avec une fourchette de prix", () => {
    expect(searchRequestParams({ price_min: "10" }, 2)).toEqual({ price_min: "10", currency: "USD", page: 2, page_size: 12 });
    expect(searchRequestParams({ price_max: "9000", currency: "CDF" }, 1)).toMatchObject({ currency: "CDF" });
  });

  it("n'envoie ni le tri par défaut ni la note sans choix explicite (règle 4)", () => {
    expect(searchRequestParams({ sort: "relevance" }, 1)).toEqual({ page: 1, page_size: 12 });
    expect(searchRequestParams({ sort: "rating", min_rating: "4" }, 1)).toMatchObject({ sort: "rating", min_rating: "4" });
  });

  it("la commune sert de référence de proximité", () => {
    expect(searchRequestParams({ commune: "c1" }, 1)).toMatchObject({ commune: "c1", near: "c1" });
  });

  it("accepte l'enveloppe paginée comme un ancien tableau", () => {
    expect(toSearchPage({ count: 30, next: "x", previous: null, results: [] })).toMatchObject({ count: 30, next: "x" });
    expect(toSearchPage([{ id: "a" }])).toMatchObject({ count: 1, next: null });
  });

  it("traduit un 400 en message français, avec repli sur le détail du serveur", () => {
    const error = (data: object, status = 400) => ({ response: { status, data } });
    expect(searchErrorMessage(error({ code: "invalid_price_range" }))).toBe("Le prix minimum dépasse le prix maximum.");
    expect(searchErrorMessage(error({ code: "inconnu", detail: "Message du serveur." }))).toBe("Message du serveur.");
    expect(searchErrorMessage(error({}, 500))).toBeNull();
  });
});

describe("prix et partage", () => {
  it("affiche « Sur devis » sans montant ni devise", () => {
    expect(offerPriceLabel({ price: null, currency: "USD", is_quote_only: true })).toBe("Sur devis");
    expect(offerPriceLabel({ price: "20.00", currency: "USD" })).toBe("20 $");
  });

  it("préfère l'URL canonique du serveur, sinon le chemin canonique", () => {
    expect(shareUrl("https://site.test/post/1", "/post/1")).toBe("https://site.test/post/1");
    expect(shareUrl(undefined, "/seller/organization/2")).toBe(`${window.location.origin}/seller/organization/2`);
  });

  it("encode le lien pour chaque réseau", () => {
    const targets = shareTargets("https://site.test/post/1", "Vélo & casque");
    expect(targets.map((t) => t.network)).toEqual(["whatsapp", "facebook", "x", "linkedin"]);
    expect(targets[0].href).toBe(`https://api.whatsapp.com/send?text=${encodeURIComponent("Vélo & casque https://site.test/post/1")}`);
    // Partage seulement : aucun numéro de destinataire (règle 10)
    expect(targets[0].href).not.toContain("phone=");
    expect(targets[1].href).toContain("u=https%3A%2F%2Fsite.test%2Fpost%2F1");
    expect(targets[3].href).toBe(`https://www.linkedin.com/sharing/share-offsite/?url=https%3A%2F%2Fsite.test%2Fpost%2F1`);
  });
});

import { describe, expect, it } from "vitest";
import { parseMarkdown, safeHref } from "./markdown";

describe("safeHref", () => {
  it("accepte http, https et mailto", () => {
    expect(safeHref("https://exemple.cd/a")).toBe("https://exemple.cd/a");
    expect(safeHref("http://exemple.cd")).toBe("http://exemple.cd");
    expect(safeHref("mailto:aide@exemple.cd")).toBe("mailto:aide@exemple.cd");
  });
  it("refuse javascript:, data:, vbscript: et les variantes déguisées", () => {
    for (const bad of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "java\nscript:alert(1)", "data:text/html,x", "vbscript:x", "//evil.cd", "/relatif"]) {
      expect(safeHref(bad)).toBeNull();
    }
  });
});

describe("parseMarkdown", () => {
  it("titres, listes, gras, paragraphes", () => {
    const blocks = parseMarkdown("# Titre\n\nUn **gras** ici.\n\n- a\n- b\n\n1. un\n2. deux");
    expect(blocks.map((b) => b.type)).toEqual(["heading", "paragraph", "list", "list"]);
    expect(blocks[0]).toMatchObject({ level: 2 });
    expect(blocks[2]).toMatchObject({ ordered: false });
    expect(blocks[3]).toMatchObject({ ordered: true });
  });
  it("un lien javascript: devient du texte simple", () => {
    const [p] = parseMarkdown("[clic](javascript:alert(1))");
    expect(p).toMatchObject({ type: "paragraph", children: [{ type: "text", text: "clic" }] });
  });
  it("les balises HTML restent du texte (échappées au rendu)", () => {
    const [p] = parseMarkdown("<script>alert(1)</script>");
    expect(p).toMatchObject({ children: [{ type: "text", text: "<script>alert(1)</script>" }] });
  });
});

describe("parseMarkdown : citations et tableaux (ECA-04)", () => {
  it("une citation `>` devient un bloc quote (lignes consécutives réunies)", () => {
    const blocks = parseMarkdown("Avant.\n\n> ⚖️ À valider par un juriste : **âge** minimum\n> et mineurs.\n\nAprès.");
    expect(blocks.map((b) => b.type)).toEqual(["paragraph", "quote", "paragraph"]);
    expect(blocks[1]).toMatchObject({
      type: "quote",
      children: [{ type: "text", text: "⚖️ À valider par un juriste : " }, { type: "bold" }, { type: "text", text: " minimum et mineurs." }],
    });
  });

  it("un tableau avec séparateur : en-tête et lignes, crochets conservés en texte", () => {
    const [table] = parseMarkdown("| Donnée | Durée |\n|---|---|\n| Compte | Tant que le compte est ouvert |\n| Pièces | [À compléter] |");
    expect(table).toMatchObject({
      type: "table",
      header: [[{ text: "Donnée" }], [{ text: "Durée" }]],
      rows: [
        [[{ text: "Compte" }], [{ text: "Tant que le compte est ouvert" }]],
        [[{ text: "Pièces" }], [{ text: "[À compléter]" }]],
      ],
    });
  });

  it("une ligne `|` sans séparateur reste un paragraphe", () => {
    expect(parseMarkdown("| a | b |").map((b) => b.type)).toEqual(["paragraph"]);
  });
});

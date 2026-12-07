import { describe, expect, it } from "vitest";
import { qrMatrix, qrPath } from "./qr";

const TOKEN = "CPT1.0123456789abcdef0123456789abcdef.AbCdEfGhIjKlMnOpQrStUvWxYz012345";

describe("QR d'un billet", () => {
  it("produit une grille carrée avec les trois repères d'angle", async () => {
    const matrix = await qrMatrix(TOKEN);
    const size = matrix.length;
    expect(size).toBeGreaterThanOrEqual(21);
    expect(matrix.every((row) => row.length === size)).toBe(true);
    // coin supérieur gauche, supérieur droit, inférieur gauche : module noir des repères
    expect(matrix[0][0] && matrix[0][size - 1] && matrix[size - 1][0]).toBe(true);
  });

  it("deux contenus différents donnent deux images différentes", async () => {
    expect(qrPath(await qrMatrix(TOKEN))).not.toBe(qrPath(await qrMatrix(TOKEN.replace("AbCd", "ZyXw"))));
  });

  it("le tracé reste dans la grille décalée de la marge", () => {
    expect(qrPath([[true, false], [false, true]], 4)).toBe("M4 4h1v1h-1zM5 5h1v1h-1z");
  });
});

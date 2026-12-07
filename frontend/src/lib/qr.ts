// Image du QR d'un billet, dessinée côté client à partir du contenu `CPT1.…` reçu du serveur (aucun service externe).
// Le contenu n'est ni journalisé ni stocké : il n'existe que le temps du calcul de la grille.

/** Marge blanche autour du code (4 modules, minimum de la norme). */
export const QR_QUIET_ZONE = 4;

/** Grille du QR (true = module noir). Niveau de correction M. La bibliothèque est chargée à la demande (hors paquet initial). */
export async function qrMatrix(text: string): Promise<boolean[][]> {
  const { default: qrcode } = await import("qrcode-generator");
  const qr = qrcode(0, "M");
  qr.addData(text, "Byte");
  qr.make();
  const size = qr.getModuleCount();
  return Array.from({ length: size }, (_, row) => Array.from({ length: size }, (_, col) => qr.isDark(row, col)));
}

/** Tracé SVG (un segment par suite de modules noirs d'une ligne), décalé de la marge. */
export function qrPath(matrix: boolean[][], margin: number = QR_QUIET_ZONE): string {
  const parts: string[] = [];
  matrix.forEach((row, y) => {
    let x = 0;
    while (x < row.length) {
      if (!row[x]) {
        x += 1;
        continue;
      }
      const start = x;
      while (x < row.length && row[x]) x += 1;
      parts.push(`M${start + margin} ${y + margin}h${x - start}v1h-${x - start}z`);
    }
  });
  return parts.join("");
}

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Skeleton } from "@/components/ui/skeleton";
import { QR_QUIET_ZONE, qrMatrix, qrPath } from "@/lib/qr";

interface TicketQrProps {
  /** Contenu du QR reçu du serveur, encodé tel quel. Jamais affiché en texte, jamais journalisé. */
  token: string;
  /** Code lisible du billet (`TKT-…`), seul identifiant donné aux lecteurs d'écran. */
  code: string;
  size?: number;
}

/** QR code en SVG, noir sur blanc quel que soit le thème (lisibilité du scanner). */
export function TicketQr({ token, code, size = 208 }: TicketQrProps) {
  const { t } = useTranslation();
  const [matrix, setMatrix] = useState<boolean[][] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setMatrix(null);
    setFailed(false);
    qrMatrix(token)
      .then((m) => !cancelled && setMatrix(m))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [token]);

  if (failed) return <p className="text-sm text-destructive">{t("events.ticket.qrFailed")}</p>;
  if (!matrix) return <Skeleton className="rounded-xl" style={{ width: size, height: size }} />;

  const total = matrix.length + QR_QUIET_ZONE * 2;
  return (
    <svg
      role="img"
      aria-label={t("events.ticket.qrAlt", { code })}
      viewBox={`0 0 ${total} ${total}`}
      width={size}
      height={size}
      shapeRendering="crispEdges"
      className="rounded-xl border bg-white"
    >
      <rect width={total} height={total} fill="#fff" />
      <path d={qrPath(matrix)} fill="#000" />
    </svg>
  );
}

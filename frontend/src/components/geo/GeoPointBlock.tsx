import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, LocateFixed, Trash2 } from "lucide-react";
import { toast } from "sonner";
import type { GeoTargetKind, Uuid } from "@/api/types";
import { Button } from "@/components/ui/button";
import { useClearGeoPoint, useSetGeoPoint } from "@/hooks/use-geo";
import { apiErrorMessage } from "@/lib/errors";
import { getBrowserPosition, GeoPositionError } from "@/lib/geo";

/**
 * « Position approximative » d'une offre ou d'une organisation (PUT/DELETE geo/points/…).
 * Le serveur ne garde qu'une zone d'environ 500 m et ne la renvoie jamais : aucun état « enregistré » n'est relu.
 */
export function GeoPointBlock({ kind, id }: { kind: GeoTargetKind; id: Uuid }) {
  const { t } = useTranslation();
  const setPoint = useSetGeoPoint(kind, id);
  const clearPoint = useClearGeoPoint(kind, id);
  const [locating, setLocating] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const busy = locating || setPoint.isPending || clearPoint.isPending;

  const use = async () => {
    setMessage(null);
    setLocating(true);
    try {
      const position = await getBrowserPosition();
      await setPoint.mutateAsync(position);
      setMessage({ tone: "ok", text: t("geo.point.saved") });
      toast.success(t("geo.point.saved"));
    } catch (error) {
      const text = error instanceof GeoPositionError ? t(`geo.issue.${error.reason}`) : apiErrorMessage(error, t("geo.point.saveFailed"));
      setMessage({ tone: "error", text });
    } finally {
      setLocating(false);
    }
  };

  const remove = async () => {
    setMessage(null);
    try {
      await clearPoint.mutateAsync();
      setMessage({ tone: "ok", text: t("geo.point.cleared") });
    } catch (error) {
      setMessage({ tone: "error", text: apiErrorMessage(error, t("geo.point.clearFailed")) });
    }
  };

  return (
    <section aria-labelledby={`geo-point-${kind}`} className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id={`geo-point-${kind}`} className="text-lg font-bold">
        {t("geo.point.title")}
      </h2>
      <p className="text-sm text-muted-foreground">{t("geo.point.hint")}</p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" onClick={() => void use()} disabled={busy}>
          {locating || setPoint.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <LocateFixed aria-hidden />}
          {t("geo.point.use")}
        </Button>
        <Button type="button" variant="ghost" onClick={() => void remove()} disabled={busy}>
          {clearPoint.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Trash2 aria-hidden />}
          {t("geo.point.remove")}
        </Button>
      </div>
      <p role="status" className={message?.tone === "error" ? "text-sm text-destructive" : "text-sm text-muted-foreground"}>
        {message?.text}
      </p>
    </section>
  );
}

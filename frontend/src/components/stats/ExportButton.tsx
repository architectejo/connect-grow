import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Download, Loader2 } from "lucide-react";
import type { StatsDays } from "@/api/types";
import { Button } from "@/components/ui/button";
import { StatsExportError, useStatsExport } from "@/hooks/use-stats";

interface ExportButtonProps {
  /** Chemin relatif de l'export, ex. `stats/context/export/`. */
  path: string;
  days?: StatsDays;
  fallbackName: string;
  /** `csv_export.allowed` : faux grise le bouton avec une explication. */
  allowed: boolean;
}

/** Export CSV : téléchargement avec le jeton ; 403 plan, 403 droit et 429 ont chacun leur message. */
export function ExportButton({ path, days, fallbackName, allowed }: ExportButtonProps) {
  const { t } = useTranslation();
  const exporter = useStatsExport();
  const kind = exporter.error instanceof StatsExportError ? exporter.error.kind : exporter.error ? "other" : null;
  const errorKey = kind === "plan" ? "planRequired" : kind === "forbidden" ? "forbidden" : kind === "rateLimited" ? "rateLimited" : kind === "network" ? "network" : "failed";

  return (
    <div className="flex flex-col items-start gap-1.5 sm:items-end">
      <Button
        type="button"
        variant="outline"
        className="min-h-11"
        disabled={!allowed || exporter.isPending}
        aria-describedby="stats-export-feedback"
        onClick={() => exporter.mutate({ path, days, fallbackName })}
      >
        {exporter.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}
        {exporter.isPending ? t("statsPage.export.busy") : t("statsPage.export.button")}
      </Button>
      <div id="stats-export-feedback" className="max-w-xs text-xs sm:text-right">
        {!allowed && (
          <p className="text-muted-foreground">
            {t("statsPage.export.disabledHint")}{" "}
            <Link to="/plans" className="font-semibold text-primary hover:underline">
              {t("statsPage.export.seePlans")}
            </Link>
          </p>
        )}
        {exporter.isSuccess && (
          <p role="status" className="text-success">
            {t("statsPage.export.done")}
          </p>
        )}
        {kind && (
          <p role="alert" className="text-destructive">
            {t(`statsPage.export.${errorKey}`)}
            {kind === "plan" && (
              <>
                {" "}
                <Link to="/plans" className="font-semibold underline">
                  {t("statsPage.export.seePlans")}
                </Link>
              </>
            )}
          </p>
        )}
      </div>
    </div>
  );
}

import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { BarChart3 } from "lucide-react";
import type { StatsOrganicPoint, StatsOrganicTotals } from "@/api/types";
import { EmptyState } from "@/components/common";
import { availableMetrics, hasAnyActivity, type OrganicMetric } from "@/lib/stats";
import { cn } from "@/lib/utils";
import { StatCard } from "./StatsParts";
import { StatsChart } from "./StatsChart";

interface OrganicSectionProps {
  title: string;
  note?: string;
  series: StatsOrganicPoint[];
  totals: StatsOrganicTotals;
  emptyText: string;
  /** Contenu supplémentaire à côté des tuiles (abonnés au total). */
  extraCard?: ReactNode;
  /** Faux : seulement les tuiles de comparaison (pas de série jour par jour). */
  showChart?: boolean;
}

/** Statistiques organiques (toutes provenances) : tuiles avec comparaison, courbe d'un indicateur au choix, tableau. */
export function OrganicSection({ title, note, series, totals, emptyText, extraCard, showChart = true }: OrganicSectionProps) {
  const { t } = useTranslation();
  const metrics = availableMetrics(series, totals);
  const [selected, setSelected] = useState<OrganicMetric>("views");
  const current = metrics.includes(selected) ? selected : (metrics[0] ?? "views");
  const empty = !hasAnyActivity(series as unknown as Record<string, unknown>[], metrics);
  const columns = metrics.map((metric) => ({ key: metric, label: t(`statsPage.metrics.${metric}`) }));

  return (
    <section aria-labelledby="stats-organic-title" className="space-y-4 rounded-2xl border bg-card p-4 shadow-soft sm:p-6">
      <div>
        <h2 id="stats-organic-title" className="flex items-center gap-2 text-lg font-bold">
          <BarChart3 className="h-5 w-5 text-primary" aria-hidden /> {title}
        </h2>
        {note && <p className="mt-1 text-sm text-muted-foreground">{note}</p>}
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
        {metrics.map((metric) => (
          <StatCard
            key={metric}
            label={t(`statsPage.metrics.${metric}`)}
            comparison={totals[metric]}
            hint={metric === "views" || metric === "favorites" || metric === "new_followers" ? t(`statsPage.metricsHint.${metric}`) : undefined}
          />
        ))}
        {extraCard}
      </div>

      {!showChart ? null : empty ? (
        <EmptyState icon={BarChart3} title={t("statsPage.empty.title")} description={emptyText} className="py-10" />
      ) : (
        <>
          <div role="radiogroup" aria-label={t("statsPage.chart.metricChoice")} className="flex flex-wrap gap-1.5">
            {metrics.map((metric) => (
              <button
                key={metric}
                type="button"
                role="radio"
                aria-checked={current === metric}
                onClick={() => setSelected(metric)}
                className={cn(
                  "min-h-9 rounded-full border px-3 py-1 text-xs font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  current === metric ? "border-primary bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {t(`statsPage.metrics.${metric}`)}
              </button>
            ))}
          </div>
          <StatsChart
            rows={series as unknown as ({ date: string } & Record<string, number | string>)[]}
            columns={columns}
            plotted={[current]}
            title={title}
          />
        </>
      )}
    </section>
  );
}

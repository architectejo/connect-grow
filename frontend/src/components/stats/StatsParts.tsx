import { type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Minus, Sparkles, TrendingDown, TrendingUp } from "lucide-react";
import type { StatsComparison, StatsDays } from "@/api/types";
import { STATS_DAYS, changeKind, formatExact, formatPercent } from "@/lib/stats";
import { cn } from "@/lib/utils";

/** Sélecteur 7 / 30 / 90 jours (groupe de boutons radio, navigable au clavier). */
export function PeriodSelector({ value, onChange }: { value: StatsDays; onChange: (days: StatsDays) => void }) {
  const { t } = useTranslation();
  return (
    <div role="radiogroup" aria-label={t("statsPage.period.label")} className="flex rounded-lg bg-muted p-1">
      {STATS_DAYS.map((days) => (
        <button
          key={days}
          type="button"
          role="radio"
          aria-checked={value === days}
          onClick={() => onChange(days)}
          className={cn(
            "min-h-9 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            value === days ? "bg-card text-foreground shadow-soft" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {t(`statsPage.period.ranges.${days}`)}
        </button>
      ))}
    </div>
  );
}

/** Évolution face à la période précédente : icône ET texte (jamais la couleur seule). */
export function ChangeIndicator({ comparison }: { comparison: StatsComparison }) {
  const { t } = useTranslation();
  const kind = changeKind(comparison);
  const value = comparison.change_percent === null ? "" : formatPercent(Math.abs(comparison.change_percent));
  const Icon = kind === "up" ? TrendingUp : kind === "down" ? TrendingDown : kind === "new" ? Sparkles : Minus;
  return (
    <p className={cn("flex items-center gap-1 text-xs font-medium", kind === "up" ? "text-success" : kind === "down" ? "text-destructive" : "text-muted-foreground")}>
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
      <span>{t(`statsPage.change.${kind}`, { value })}</span>
    </p>
  );
}

interface StatCardProps {
  label: string;
  hint?: string;
  comparison?: StatsComparison;
  value?: string;
  children?: ReactNode;
}

/** Tuile d'un indicateur : total de la période, évolution et valeur de la période précédente. */
export function StatCard({ label, hint, comparison, value, children }: StatCardProps) {
  const { t } = useTranslation();
  return (
    <div className="rounded-2xl border bg-card p-4 shadow-soft">
      <p className="text-sm font-medium text-muted-foreground">{label}</p>
      <p className="mt-2 font-display text-2xl font-extrabold tabular-nums">{value ?? formatExact(comparison?.current)}</p>
      {comparison && (
        <div className="mt-1 space-y-0.5">
          <ChangeIndicator comparison={comparison} />
          <p className="text-xs text-muted-foreground">{t("statsPage.change.previous", { value: formatExact(comparison.previous) })}</p>
        </div>
      )}
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
      {children}
    </div>
  );
}

import { useTranslation } from "react-i18next";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { buildMonthGrid, shiftMonth } from "@/lib/events";
import { formatMonthYear } from "@/lib/format";
import { cn } from "@/lib/utils";

interface MonthCalendarProps {
  month: string;
  /** Nombre d'événements par jour (`AAAA-MM-JJ`) ; les jours absents n'ont aucun événement. */
  counts: Record<string, number>;
  selectedDay: string | null;
  onSelectDay: (day: string | null) => void;
  onMonthChange: (month: string) => void;
  isFetching?: boolean;
}

const WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"] as const;

/**
 * Calendrier mensuel. Chaque jour est un vrai bouton (clavier, lecteur d'écran) ; seuls les jours avec événements
 * sont activables. La liste des événements du mois reste sous la grille (vue liste équivalente).
 */
export function MonthCalendar({ month, counts, selectedDay, onSelectDay, onMonthChange, isFetching }: MonthCalendarProps) {
  const { t } = useTranslation();
  const grid = buildMonthGrid(month);
  const label = formatMonthYear(`${month}-15T12:00:00+01:00`);

  return (
    <section aria-label={t("events.calendar.label")} className="rounded-2xl border bg-card p-3 shadow-soft sm:p-5">
      <div className="mb-3 flex items-center justify-between gap-2">
        <Button type="button" variant="outline" size="icon" aria-label={t("events.calendar.previous")} onClick={() => onMonthChange(shiftMonth(month, -1))}>
          <ChevronLeft aria-hidden />
        </Button>
        <h2 className={cn("text-lg font-bold capitalize", isFetching && "opacity-60")} aria-live="polite">
          {label}
        </h2>
        <Button type="button" variant="outline" size="icon" aria-label={t("events.calendar.next")} onClick={() => onMonthChange(shiftMonth(month, 1))}>
          <ChevronRight aria-hidden />
        </Button>
      </div>

      <div role="grid" aria-label={label} className="grid grid-cols-7 gap-1">
        <div role="row" className="contents">
          {WEEKDAY_KEYS.map((key) => (
            <div key={key} role="columnheader" className="py-1 text-center text-xs font-semibold text-muted-foreground">
              {t(`events.calendar.weekdays.${key}`)}
            </div>
          ))}
        </div>
        {grid.map((week, i) => (
          <div key={i} role="row" className="contents">
            {week.map((day, j) => {
              if (!day) return <div key={j} role="gridcell" aria-hidden className="min-h-12" />;
              const count = counts[day] ?? 0;
              const selected = selectedDay === day;
              return (
                <div key={day} role="gridcell" className="min-h-12">
                  <button
                    type="button"
                    disabled={count === 0}
                    aria-pressed={count > 0 ? selected : undefined}
                    aria-label={count > 0 ? t("events.calendar.dayWithEvents", { day: Number(day.slice(8)), count }) : undefined}
                    onClick={() => onSelectDay(selected ? null : day)}
                    className={cn(
                      "flex h-full min-h-12 w-full flex-col items-center justify-center gap-0.5 rounded-lg text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      count === 0 && "text-muted-foreground",
                      count > 0 && !selected && "bg-primary/10 font-bold text-primary hover:bg-primary/20",
                      selected && "bg-primary font-bold text-primary-foreground",
                    )}
                  >
                    <span>{Number(day.slice(8))}</span>
                    {count > 0 && <span className="text-[10px] leading-none" aria-hidden>{"•".repeat(Math.min(count, 3))}</span>}
                  </button>
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </section>
  );
}

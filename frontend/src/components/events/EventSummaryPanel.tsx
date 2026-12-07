import { useTranslation } from "react-i18next";
import { ErrorState } from "@/components/common";
import { Skeleton } from "@/components/ui/skeleton";
import { useEventSummary } from "@/hooks/use-events";
import { formatPrice } from "@/lib/format";

/** Bilan : billets émis, entrées contrôlées, ventes brutes. Aucune liste nominative, aucune commission (règles 6 et 10). */
export function EventSummaryPanel({ eventId }: { eventId: string }) {
  const { t } = useTranslation();
  const { data, isLoading, isError, refetch, isFetching } = useEventSummary(eventId);

  return (
    <section aria-labelledby="summary-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="summary-title" className="font-display text-lg font-bold">
        {t("events.summary.title")}
      </h2>
      {isLoading ? (
        <Skeleton className="h-32 rounded-xl" />
      ) : isError || !data ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} className="py-8" />
      ) : (
        <>
          <dl className="grid grid-cols-3 gap-3 text-center">
            <div className="rounded-xl bg-muted/50 p-3">
              <dt className="text-xs text-muted-foreground">{t("events.summary.issued")}</dt>
              <dd className="font-display text-2xl font-extrabold tabular-nums">{data.totals.issued}</dd>
            </div>
            <div className="rounded-xl bg-muted/50 p-3">
              <dt className="text-xs text-muted-foreground">{t("events.summary.checkedIn")}</dt>
              <dd className="font-display text-2xl font-extrabold tabular-nums">{data.totals.checked_in}</dd>
            </div>
            <div className="rounded-xl bg-muted/50 p-3">
              <dt className="text-xs text-muted-foreground">{t("events.summary.rate")}</dt>
              <dd className="font-display text-2xl font-extrabold tabular-nums">{Math.round(data.totals.attendance_rate * 100)} %</dd>
            </div>
          </dl>

          {data.ticket_types.length > 0 && (
            <table className="w-full text-sm">
              <caption className="sr-only">{t("events.summary.byType")}</caption>
              <thead>
                <tr className="text-left text-xs text-muted-foreground">
                  <th scope="col" className="py-1 font-medium">{t("events.types.name")}</th>
                  <th scope="col" className="py-1 text-right font-medium">{t("events.summary.sold")}</th>
                  <th scope="col" className="py-1 text-right font-medium">{t("events.summary.remaining")}</th>
                  <th scope="col" className="py-1 text-right font-medium">{t("events.summary.checkedIn")}</th>
                </tr>
              </thead>
              <tbody>
                {data.ticket_types.map((type) => (
                  <tr key={type.id} className="border-t">
                    <th scope="row" className="py-2 text-left font-medium">{type.name}</th>
                    <td className="py-2 text-right tabular-nums">{type.sold}</td>
                    <td className="py-2 text-right tabular-nums">{type.remaining}</td>
                    <td className="py-2 text-right tabular-nums">{type.checked_in}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {data.revenue && (
            <div>
              <h3 className="text-sm font-semibold">{t("events.summary.revenue")}</h3>
              {data.revenue.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("events.summary.noRevenue")}</p>
              ) : (
                <ul className="mt-1 space-y-0.5">
                  {data.revenue.map((r) => (
                    <li key={r.currency} className="font-display font-bold tabular-nums">
                      {formatPrice(r.amount, r.currency)}
                    </li>
                  ))}
                </ul>
              )}
              <p className="mt-1 text-xs text-muted-foreground">{t("events.summary.revenueNote")}</p>
            </div>
          )}
          <p className="text-xs text-muted-foreground">{t("events.summary.privacy")}</p>
        </>
      )}
    </section>
  );
}

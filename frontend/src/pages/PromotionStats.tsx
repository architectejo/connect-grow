import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft } from "lucide-react";
import { AccountShell } from "@/components/layout/AccountShell";
import { EmptyState, StatusBadge } from "@/components/common";
import { PromotionStatusBadge } from "@/components/billing/Status";
import { StatCard } from "@/components/stats/StatsParts";
import { StatsChart } from "@/components/stats/StatsChart";
import { OrganicSection } from "@/components/stats/OrganicSection";
import { ExportButton } from "@/components/stats/ExportButton";
import { StatsError, StatsSkeleton } from "@/components/stats/StatsStates";
import { usePromotionStats } from "@/hooks/use-stats";
import { formatLongDate } from "@/lib/format";
import { formatExact, formatPercent } from "@/lib/stats";

/**
 * Statistiques d'une promotion : affichages, clics, taux de clic sur la période payée, et activité de la cible comparée à
 * la même durée avant le démarrage. Le bloc « Sponsorisé » est libellé comme tel et séparé de l'activité organique (règle 5).
 */
const PromotionStats = () => {
  const { t } = useTranslation();
  const { id } = useParams<{ id: string }>();
  const query = usePromotionStats(id);
  const data = query.data;
  const started = !!data?.period;

  return (
    <AccountShell className="space-y-6">
      <header className="space-y-3">
        <Link to="/billing?tab=promotions" className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline">
          <ArrowLeft className="h-4 w-4" aria-hidden /> {t("statsPage.backBilling")}
        </Link>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="text-sm font-medium text-muted-foreground">{t("statsPage.eyebrow")}</p>
            <h1 className="mt-1 flex flex-wrap items-center gap-2 text-2xl font-extrabold md:text-3xl">
              {t("statsPage.promotionTitle")} {data && <StatusBadge kind="sponsored" size="md" />}
            </h1>
            {data && (
              <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                <PromotionStatusBadge status={data.status} /> {t("statsPage.promotion.target", { name: data.target.name })}
              </p>
            )}
            {data?.period && data.previous_period && (
              <p className="mt-1 text-sm text-muted-foreground">
                {t("statsPage.period.promotion", {
                  from: formatLongDate(data.period.from),
                  to: formatLongDate(data.period.to),
                  prevFrom: formatLongDate(data.previous_period.from),
                  prevTo: formatLongDate(data.previous_period.to),
                })}
              </p>
            )}
          </div>
          {data && <ExportButton path={`stats/promotions/${data.id}/export/`} fallbackName="statistiques-promotion.csv" allowed={data.csv_export.allowed} />}
        </div>
      </header>

      {query.isLoading ? (
        <StatsSkeleton />
      ) : query.isError ? (
        <StatsError error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
      ) : data ? (
        <>
          <section aria-labelledby="promo-sponsored-title" data-sponsored="true" className="space-y-4 rounded-2xl border-2 border-dashed border-sun bg-sun/10 p-4 sm:p-6">
            <div>
              <h2 id="promo-sponsored-title" className="flex flex-wrap items-center gap-2 text-lg font-bold">
                <StatusBadge kind="sponsored" size="md" /> {t("statsPage.sponsored.heading")}
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">{t("statsPage.sponsored.note")}</p>
            </div>
            {!started ? (
              <EmptyState title={t("statsPage.promotion.notStartedTitle")} description={t("statsPage.promotion.notStartedText")} className="bg-card/70 py-10" />
            ) : (
              <>
                <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
                  <StatCard label={t("statsPage.metrics.impressions")} value={formatExact(data.totals.impressions)} />
                  <StatCard label={t("statsPage.metrics.clicks")} value={formatExact(data.totals.clicks)} hint={t("statsPage.promotion.clicksNote")} />
                  <StatCard
                    label={t("statsPage.metrics.clickRate")}
                    value={data.totals.click_rate_percent === null ? "—" : t("statsPage.sponsored.clickRateValue", { value: formatPercent(data.totals.click_rate_percent) })}
                    hint={data.totals.click_rate_percent === null ? t("statsPage.promotion.noImpressions") : undefined}
                  />
                </div>
                <StatsChart
                  rows={data.series}
                  columns={[
                    { key: "impressions", label: t("statsPage.metrics.impressions") },
                    { key: "clicks", label: t("statsPage.metrics.clicks") },
                  ]}
                  plotted={["impressions", "clicks"]}
                  title={t("statsPage.sponsored.title")}
                />
              </>
            )}
          </section>

          {data.target_activity && (
            <OrganicSection
              title={t("statsPage.promotion.activityTitle")}
              note={t("statsPage.promotion.activityNote")}
              series={[]}
              showChart={false}
              totals={data.target_activity}
              emptyText={t("statsPage.empty.textOffer")}
            />
          )}
        </>
      ) : null}
    </AccountShell>
  );
};

export default PromotionStats;

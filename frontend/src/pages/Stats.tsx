import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Users } from "lucide-react";
import { AccountShell } from "@/components/layout/AccountShell";
import { StatCard, PeriodSelector } from "@/components/stats/StatsParts";
import { OrganicSection } from "@/components/stats/OrganicSection";
import { SponsoredSection } from "@/components/stats/SponsoredSection";
import { ExportButton } from "@/components/stats/ExportButton";
import { StatsDenied, StatsError, StatsSkeleton } from "@/components/stats/StatsStates";
import { ProvenanceCard } from "@/components/geo/ProvenanceCard";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useContextStats } from "@/hooks/use-stats";
import { DASHBOARD_CAPABILITY, lacksCapability } from "@/lib/dashboard";
import { formatLongDate } from "@/lib/format";
import { formatExact, parseStatsDays } from "@/lib/stats";

/** Statistiques du profil actif (compte, prestataire ou organisation) : séries, abonnés, top 5 des offres. */
const Stats = () => {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const [params, setParams] = useSearchParams();
  const days = parseStatsDays(params.get("days"));
  const denied = lacksCapability(active, DASHBOARD_CAPABILITY);
  const query = useContextStats(days, !denied);
  const data = query.data;

  return (
    <AccountShell className="space-y-6">
      <header className="space-y-3">
        <Link to="/dashboard" className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline">
          <ArrowLeft className="h-4 w-4" aria-hidden /> {t("statsPage.backDashboard")}
        </Link>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="text-sm font-medium text-muted-foreground">{t("statsPage.eyebrow")}</p>
            <h1 className="mt-1 text-2xl font-extrabold md:text-3xl">{t("statsPage.contextTitle", { name: data?.name ?? active.name })}</h1>
            {data && (
              <p className="mt-1 text-sm text-muted-foreground">
                {t("statsPage.period.compare", {
                  from: formatLongDate(data.period.from),
                  to: formatLongDate(data.period.to),
                  prevFrom: formatLongDate(data.previous_period.from),
                  prevTo: formatLongDate(data.previous_period.to),
                })}
              </p>
            )}
          </div>
          {!denied && (
            <div className="flex flex-col items-start gap-3 sm:items-end">
              <PeriodSelector value={days} onChange={(next) => setParams({ days: String(next) }, { replace: true })} />
              {data && <ExportButton path="stats/context/export/" days={days} fallbackName="statistiques-context.csv" allowed={data.csv_export.allowed} />}
            </div>
          )}
        </div>
      </header>

      {denied ? (
        <StatsDenied />
      ) : query.isLoading ? (
        <StatsSkeleton />
      ) : query.isError ? (
        <StatsError error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
      ) : data ? (
        <>
          <OrganicSection
            title={t("statsPage.organic.title")}
            note={t("statsPage.organic.note")}
            series={data.series}
            totals={data.totals}
            emptyText={t("statsPage.empty.text")}
            extraCard={
              data.followers_total !== null ? (
                <StatCard label={t("statsPage.metrics.followersTotal")} value={formatExact(data.followers_total)}>
                  <p className="mt-1 flex items-center gap-1 text-xs text-muted-foreground">
                    <Users className="h-3.5 w-3.5" aria-hidden /> {t("statsPage.followers.total", { count: data.followers_total })}
                  </p>
                </StatCard>
              ) : undefined
            }
          />

          <section aria-labelledby="stats-top-title" className="rounded-2xl border bg-card p-4 shadow-soft sm:p-6">
            <h2 id="stats-top-title" className="text-lg font-bold">
              {t("statsPage.topOffers.title")}
            </h2>
            <p className="text-sm text-muted-foreground">{t("statsPage.topOffers.subtitle")}</p>
            {data.top_offers.length === 0 ? (
              <p className="mt-3 text-sm text-muted-foreground">{t("statsPage.topOffers.empty")}</p>
            ) : (
              <ol className="mt-3 divide-y rounded-xl border">
                {data.top_offers.map((offer) => (
                  <li key={offer.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                    <div className="min-w-0">
                      <Link to={`/stats/offers/${offer.id}`} className="line-clamp-1 font-semibold hover:text-primary" aria-label={t("statsPage.topOffers.open", { title: offer.title })}>
                        {offer.title}
                      </Link>
                      <p className="text-xs tabular-nums text-muted-foreground">
                        {t("statsPage.topOffers.item", { views: t("statsPage.topOffers.views", { count: offer.views, formatted: formatExact(offer.views) }), contacts: t("statsPage.topOffers.contacts", { count: offer.contacts, formatted: formatExact(offer.contacts) }) })}
                      </p>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>

          <SponsoredSection block={data.sponsored} />
          {active.type === "ORGANIZATION" && <ProvenanceCard kind="organization" id={active.id} />}
        </>
      ) : null}
    </AccountShell>
  );
};

export default Stats;

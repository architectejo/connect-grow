import { Link, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft } from "lucide-react";
import { AccountShell } from "@/components/layout/AccountShell";
import { PeriodSelector } from "@/components/stats/StatsParts";
import { OrganicSection } from "@/components/stats/OrganicSection";
import { SponsoredSection } from "@/components/stats/SponsoredSection";
import { ExportButton } from "@/components/stats/ExportButton";
import { StatsError, StatsSkeleton } from "@/components/stats/StatsStates";
import { ProvenanceCard } from "@/components/geo/ProvenanceCard";
import { useOfferStats } from "@/hooks/use-stats";
import { formatLongDate } from "@/lib/format";
import { parseStatsDays } from "@/lib/stats";

/** Statistiques d'une offre : le serveur déduit le profil propriétaire de l'offre (pas d'en-tête de profil). */
const OfferStats = () => {
  const { t } = useTranslation();
  const { id } = useParams<{ id: string }>();
  const [params, setParams] = useSearchParams();
  const days = parseStatsDays(params.get("days"));
  const query = useOfferStats(id, days);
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
            <h1 className="mt-1 text-2xl font-extrabold md:text-3xl">{data ? t("statsPage.offerTitle", { name: data.name }) : t("statsPage.offerTitleFallback")}</h1>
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
          <div className="flex flex-col items-start gap-3 sm:items-end">
            <PeriodSelector value={days} onChange={(next) => setParams({ days: String(next) }, { replace: true })} />
            {data && <ExportButton path={`stats/offers/${data.id}/export/`} days={days} fallbackName="statistiques-offer.csv" allowed={data.csv_export.allowed} />}
          </div>
        </div>
      </header>

      {query.isLoading ? (
        <StatsSkeleton />
      ) : query.isError ? (
        <StatsError error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
      ) : data ? (
        <>
          <OrganicSection title={t("statsPage.organic.title")} note={t("statsPage.organic.note")} series={data.series} totals={data.totals} emptyText={t("statsPage.empty.textOffer")} />
          <SponsoredSection block={data.sponsored} promoteHref={`/promote/offer/${data.id}`} />
          <ProvenanceCard kind="offer" id={data.id} />
        </>
      ) : null}
    </AccountShell>
  );
};

export default OfferStats;

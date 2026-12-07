import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { SponsoredStatsBlock } from "@/api/types";
import { EmptyState, StatusBadge } from "@/components/common";
import { PromotionStatusBadge } from "@/components/billing/Status";
import { Button } from "@/components/ui/button";
import { formatLongDate } from "@/lib/format";
import { clickRate, formatExact, formatPercent } from "@/lib/stats";
import { StatCard } from "./StatsParts";
import { StatsChart } from "./StatsChart";

interface SponsoredSectionProps {
  block: SponsoredStatsBlock;
  /** Lien « Promouvoir » proposé quand rien n'a été diffusé (offre). */
  promoteHref?: string;
}

/**
 * Statistiques « Sponsorisé » : bloc séparé et libellé comme tel (règle 5). Les affichages et clics ne sont jamais
 * additionnés aux vues, contacts, partages ni favoris. Aucune donnée de visiteur.
 */
export function SponsoredSection({ block, promoteHref }: SponsoredSectionProps) {
  const { t } = useTranslation();
  const rate = clickRate(block.totals.impressions.current, block.totals.clicks.current);
  const empty = block.promotions.length === 0 && block.totals.impressions.current === 0 && block.totals.clicks.current === 0;
  const columns = [
    { key: "impressions", label: t("statsPage.metrics.impressions") },
    { key: "clicks", label: t("statsPage.metrics.clicks") },
  ];

  return (
    <section aria-labelledby="stats-sponsored-title" data-sponsored="true" className="space-y-4 rounded-2xl border-2 border-dashed border-sun bg-sun/10 p-4 sm:p-6">
      <div>
        <h2 id="stats-sponsored-title" className="flex flex-wrap items-center gap-2 text-lg font-bold">
          <StatusBadge kind="sponsored" size="md" /> {t("statsPage.sponsored.heading")}
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">{t("statsPage.sponsored.note")}</p>
      </div>

      {empty ? (
        <EmptyState title={t("statsPage.sponsored.emptyTitle")} description={t("statsPage.sponsored.emptyText")} className="bg-card/70 py-10" action={
          promoteHref ? (
            <Button asChild variant="outline">
              <Link to={promoteHref}>{t("statsPage.sponsored.promote")}</Link>
            </Button>
          ) : undefined
        } />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
            <StatCard label={t("statsPage.metrics.impressions")} comparison={block.totals.impressions} />
            <StatCard label={t("statsPage.metrics.clicks")} comparison={block.totals.clicks} />
            <StatCard label={t("statsPage.metrics.clickRate")} value={rate === null ? "—" : t("statsPage.sponsored.clickRateValue", { value: formatPercent(rate) })} />
          </div>
          <StatsChart rows={block.series} columns={columns} plotted={["impressions", "clicks"]} title={t("statsPage.sponsored.title")} />

          {block.promotions.length > 0 && (
            <div>
              <h3 className="font-semibold">{t("statsPage.sponsored.promotionsTitle")}</h3>
              <p className="text-xs text-muted-foreground">{t("statsPage.sponsored.promotionsHint")}</p>
              <ul className="mt-2 divide-y rounded-xl border bg-card">
                {block.promotions.map((promotion) => (
                  <li key={promotion.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                    <div className="space-y-1">
                      <p className="flex flex-wrap items-center gap-2 font-medium">
                        {t(`statsPage.sponsored.target.${promotion.target_type}`)} <PromotionStatusBadge status={promotion.status} />
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {t("statsPage.sponsored.dates", { from: formatLongDate(promotion.starts_at), to: formatLongDate(promotion.ends_at) })}
                      </p>
                      <p className="text-xs tabular-nums text-muted-foreground">
                        {t("statsPage.sponsored.item", { impressions: formatExact(promotion.impressions), clicks: formatExact(promotion.clicks) })}
                      </p>
                    </div>
                    <Button asChild variant="link" className="h-auto p-0">
                      <Link to={`/stats/promotions/${promotion.id}`}>{t("statsPage.sponsored.open")}</Link>
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}

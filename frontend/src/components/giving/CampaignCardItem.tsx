import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { HeartHandshake } from "lucide-react";
import type { CampaignCard } from "@/api/types";
import { ImageWithFallback } from "@/components/common";
import { campaignPath, daysRemaining, gaugePercent } from "@/lib/giving";
import { formatPrice } from "@/lib/format";
import { CampaignStatusBadge } from "./badges";

/** Jauge de collecte : le total et le nombre de dons sont publics, jamais un donateur ni un montant individuel. */
export function CampaignGauge({ campaign }: { campaign: Pick<CampaignCard, "progress_percent" | "collected_amount" | "goal_amount" | "currency" | "donations_count" | "ends_at"> }) {
  const { t } = useTranslation();
  const percent = gaugePercent(campaign);
  return (
    <div className="space-y-1.5">
      <div
        role="progressbar"
        aria-label={t("campaigns.gaugeLabel", { percent })}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-2.5 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full rounded-full bg-primary transition-[width]" style={{ width: `${percent}%` }} />
      </div>
      <p className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
        <span className="font-semibold tabular-nums">
          {t("campaigns.collected", { collected: formatPrice(campaign.collected_amount, campaign.currency), goal: formatPrice(campaign.goal_amount, campaign.currency) })}
        </span>
        <span className="text-muted-foreground">{t("campaigns.percent", { percent: campaign.progress_percent })}</span>
      </p>
      <p className="flex flex-wrap justify-between gap-x-3 text-xs text-muted-foreground">
        <span>{t("campaigns.donorsCount", { count: campaign.donations_count })}</span>
        <DaysLeft endsAt={campaign.ends_at} />
      </p>
    </div>
  );
}

export function DaysLeft({ endsAt }: { endsAt: string }) {
  const { t } = useTranslation();
  const days = daysRemaining(endsAt);
  if (new Date(endsAt).getTime() <= Date.now()) return <span>{t("campaigns.ended")}</span>;
  return <span>{days <= 1 ? t("campaigns.endsToday") : t("campaigns.daysLeft", { count: days })}</span>;
}

/** Carte de campagne : tout le bloc mène à la fiche. */
export function CampaignCardItem({ campaign }: { campaign: CampaignCard }) {
  const { t } = useTranslation();
  return (
    <article className="group relative flex flex-col overflow-hidden rounded-2xl border bg-card shadow-soft transition-shadow focus-within:ring-2 focus-within:ring-ring hover:shadow-lifted">
      <ImageWithFallback src={campaign.image} alt="" wrapperClassName="aspect-[16/9]" className="h-full w-full object-cover" fallbackIcon={HeartHandshake} />
      <div className="flex flex-1 flex-col gap-3 p-4">
        {campaign.status !== "ACTIVE" && (
          <div>
            <CampaignStatusBadge status={campaign.status} />
          </div>
        )}
        <h3 className="text-lg font-bold leading-snug group-hover:text-primary">
          <Link to={campaignPath(campaign.id)} className="outline-none after:absolute after:inset-0 after:content-['']">
            {campaign.title}
          </Link>
        </h3>
        <p className="text-sm text-muted-foreground">{t("campaigns.by", { name: campaign.organization.display_name })}</p>
        <div className="mt-auto">
          <CampaignGauge campaign={campaign} />
        </div>
      </div>
    </article>
  );
}

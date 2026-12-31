import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { HeartHandshake, Loader2, Megaphone, Plus } from "lucide-react";
import type { CampaignStatus } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { CampaignGauge } from "@/components/giving/CampaignCardItem";
import { CampaignStatusBadge } from "@/components/giving/badges";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { usePromotionTarget } from "@/hooks/use-billing";
import { useManagedCampaigns } from "@/hooks/use-campaigns";
import { billingAccess } from "@/lib/billing";
import { campaignAccess } from "@/lib/giving";
import { cn } from "@/lib/utils";

const FILTERS: ("" | CampaignStatus)[] = ["", "DRAFT", "ACTIVE", "CLOSED", "SUSPENDED"];

/** Espace de l'ONG : campagnes du profil actif (organisation de type ONG). */
const CampaignsManage = () => {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const [status, setStatus] = useState<"" | CampaignStatus>("");
  const access = campaignAccess(active);
  const { data: campaigns = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useManagedCampaigns(status, access.canView);
  // Promouvoir : campagne qui accepte des dons, droit `campaign.edit` et achat au nom de l'organisation
  const promotable = (campaign: (typeof campaigns)[number]) => campaign.status === "ACTIVE" && campaign.donations_open;
  const first = campaigns.find(promotable);
  const mayPromote = access.canView && access.canEdit && billingAccess(active).canBuy;
  // La vente est coupée par défaut : une seule lecture (l'ouverture est la même pour toutes) dit si le bouton a lieu d'être
  const probe = usePromotionTarget("CAMPAIGN", first?.id ?? "", mayPromote && !!first);
  const promotionsOpen = mayPromote && probe.data?.promotable === true;

  if (!access.canView) {
    return (
      <AccountShell>
        <AccessDenied
          title={t("campaigns.manage.deniedTitle")}
          description={t("campaigns.manage.denied")}
          action={
            <Button asChild variant="outline">
              <Link to="/profiles">{t("campaigns.manage.switchProfile")}</Link>
            </Button>
          }
        />
      </AccountShell>
    );
  }

  return (
    <AccountShell>
      <PageHeader
        eyebrow={active.name}
        title={t("campaigns.manage.title")}
        description={t("campaigns.manage.description")}
        actions={
          access.canPublish && (
            <Button asChild>
              <Link to="/campaigns/manage/new">
                <Plus aria-hidden /> {t("campaigns.manage.create")}
              </Link>
            </Button>
          )
        }
      />

      <div role="group" aria-label={t("campaigns.manage.filter")} className="mb-6 flex flex-wrap gap-2">
        {FILTERS.map((value) => (
          <button
            key={value || "all"}
            type="button"
            aria-pressed={status === value}
            onClick={() => setStatus(value)}
            className={cn(
              "min-h-9 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              status === value ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
            )}
          >
            {value ? t(`campaigns.status.${value}`) : t("campaigns.manage.all")}
          </button>
        ))}
      </div>

      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-28 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : campaigns.length === 0 ? (
        <EmptyState icon={HeartHandshake} title={t("campaigns.manage.empty")} description={t("campaigns.manage.emptyHint")} />
      ) : (
        <ul className="space-y-3">
          {campaigns.map((campaign) => (
            <li key={campaign.id} className="space-y-3 rounded-2xl border bg-card p-4 shadow-soft">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <CampaignStatusBadge status={campaign.status} />
                  <h2 className="truncate font-bold">{campaign.title}</h2>
                </div>
                <div className="flex flex-wrap gap-2">
                  {promotionsOpen && promotable(campaign) && (
                    <Button asChild variant="outline" size="sm">
                      <Link to={`/promote/campaign/${campaign.id}`} aria-label={t("pay.promote.actionNamed", { title: campaign.title })}>
                        <Megaphone aria-hidden /> {t("pay.promote.action")}
                      </Link>
                    </Button>
                  )}
                  <Button asChild variant="outline" size="sm">
                    <Link to={`/campaigns/manage/${campaign.id}`}>{t("campaigns.manage.open")}</Link>
                  </Button>
                </div>
              </div>
              {campaign.status !== "DRAFT" && <CampaignGauge campaign={campaign} />}
            </li>
          ))}
        </ul>
      )}

      {hasNextPage && (
        <div className="mt-8 flex justify-center">
          <Button variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
            {isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
            {t("giving.loadMore")}
          </Button>
        </div>
      )}
    </AccountShell>
  );
};

export default CampaignsManage;

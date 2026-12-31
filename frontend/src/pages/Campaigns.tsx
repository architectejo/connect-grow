import { Fragment, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { HeartHandshake, Loader2 } from "lucide-react";
import { SponsoredResults } from "@/components/billing/SponsoredResults";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { CampaignCardItem } from "@/components/giving/CampaignCardItem";
import { AppShell } from "@/components/layout/AppShell";
import { OrganizationFilterBanner } from "@/components/organization-page/OrganizationFilterBanner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCampaigns } from "@/hooks/use-campaigns";
import { organizationFromSearch } from "@/lib/organization-filter";
import { cn } from "@/lib/utils";

const FILTERS = ["active", "closed"] as const;

/** Liste publique des campagnes ONG : titre, ONG, jauge de collecte, jours restants. Aucun donateur n'y figure. */
const Campaigns = () => {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const organization = organizationFromSearch(searchParams);
  const [status, setStatus] = useState<(typeof FILTERS)[number]>("active");
  const { data, isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useCampaigns(status, organization);
  const campaigns = data?.campaigns ?? [];
  // Emplacements « Sponsorisé » sur les campagnes en cours seulement, jamais sur la liste d'une organisation
  const sponsorable = status === "active" && !organization;
  const card = (campaign: (typeof campaigns)[number]) => (
    <li className="flex">
      <div className="flex w-full flex-col">
        <CampaignCardItem campaign={campaign} />
      </div>
    </li>
  );

  return (
    <AppShell>
      <PageHeader eyebrow={t("campaigns.eyebrow")} title={t("campaigns.title")} description={t("campaigns.description")} />
      <OrganizationFilterBanner organization={organization} />
      <div role="group" aria-label={t("campaigns.filter.label")} className="mb-6 flex flex-wrap gap-2">
        {FILTERS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={status === value}
            onClick={() => setStatus(value)}
            className={cn(
              "min-h-9 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              status === value ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
            )}
          >
            {t(`campaigns.filter.${value}`)}
          </button>
        ))}
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-72 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : campaigns.length === 0 ? (
        <EmptyState icon={HeartHandshake} title={t("campaigns.empty")} description={t("campaigns.emptyHint")} />
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {sponsorable ? (
            <SponsoredResults surface="campaigns" itemAs="li" items={campaigns} excludeIds={[]} complete={!hasNextPage}>
              {card}
            </SponsoredResults>
          ) : (
            campaigns.map((campaign) => <Fragment key={campaign.id}>{card(campaign)}</Fragment>)
          )}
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
    </AppShell>
  );
};

export default Campaigns;

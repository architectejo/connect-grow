import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { HeartHandshake, Loader2 } from "lucide-react";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { DonationStatusBadge } from "@/components/giving/badges";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useMyDonations } from "@/hooks/use-campaigns";
import { formatDateTime, formatPrice } from "@/lib/format";
import { donationPath } from "@/lib/giving";

/** « Mes dons » : toujours à titre personnel, quel que soit le profil actif. */
const MyDonations = () => {
  const { t } = useTranslation();
  const { data: donations = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useMyDonations();

  return (
    <AccountShell>
      <PageHeader title={t("campaigns.mine.title")} description={t("campaigns.mine.description")} />
      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-24 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : donations.length === 0 ? (
        <EmptyState
          icon={HeartHandshake}
          title={t("campaigns.mine.empty")}
          description={t("campaigns.mine.emptyHint")}
          action={
            <Button asChild>
              <Link to="/campaigns">{t("campaigns.mine.browse")}</Link>
            </Button>
          }
        />
      ) : (
        <ul className="space-y-3">
          {donations.map((donation) => (
            <li key={donation.id} className="flex flex-col gap-3 rounded-2xl border bg-card p-4 shadow-soft sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <DonationStatusBadge status={donation.status} />
                  <h2 className="truncate font-bold">{donation.campaign.title}</h2>
                </div>
                <p className="text-sm text-muted-foreground">
                  {donation.campaign.organization.display_name} · <time dateTime={donation.created_at}>{formatDateTime(donation.created_at)}</time>
                </p>
                <p className="font-display font-bold tabular-nums">{formatPrice(donation.amount, donation.currency)}</p>
              </div>
              <Button asChild variant="outline" size="sm">
                <Link to={donationPath(donation.id)}>{t("campaigns.mine.open")}</Link>
              </Button>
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

export default MyDonations;

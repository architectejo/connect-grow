import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Layers, Loader2 } from "lucide-react";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { SubscriptionStatusBadge } from "@/components/giving/badges";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useMySubscriptions } from "@/hooks/use-subscriptions";
import { formatLongDate, formatPrice } from "@/lib/format";
import { subscriptionPath } from "@/lib/giving";

/** « Mes abonnements » : toujours à titre personnel, quel que soit le profil actif. */
const MySubscriptions = () => {
  const { t } = useTranslation();
  const { data: subscriptions = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useMySubscriptions();

  return (
    <AccountShell>
      <PageHeader title={t("subscriptions.mine.title")} description={t("subscriptions.mine.description")} />
      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-28 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : subscriptions.length === 0 ? (
        <EmptyState
          icon={Layers}
          title={t("subscriptions.mine.empty")}
          description={t("subscriptions.mine.emptyHint")}
          action={
            <Button asChild>
              <Link to="/businesses">{t("subscriptions.findBusinesses")}</Link>
            </Button>
          }
        />
      ) : (
        <ul className="space-y-3">
          {subscriptions.map((subscription) => (
            <li key={subscription.id} className="flex flex-col gap-3 rounded-2xl border bg-card p-4 shadow-soft sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <SubscriptionStatusBadge status={subscription.status} />
                  <h2 className="truncate font-bold">{subscription.plan.name}</h2>
                </div>
                <p className="text-sm text-muted-foreground">
                  {subscription.plan.owner.display_name} · {t(`giving.perPeriod.${subscription.period}`, { price: formatPrice(subscription.price, subscription.currency) })}
                </p>
                <p className="text-sm">
                  {subscription.current_period_end
                    ? subscription.status === "CANCELLED"
                      ? t("subscriptions.mine.until", { date: formatLongDate(subscription.current_period_end) })
                      : t("subscriptions.mine.nextDue", { date: formatLongDate(subscription.current_period_end) })
                    : t("subscriptions.mine.notStarted")}
                </p>
              </div>
              <Button asChild variant="outline" size="sm">
                <Link to={subscriptionPath(subscription.id)}>{t("subscriptions.mine.open")}</Link>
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

export default MySubscriptions;

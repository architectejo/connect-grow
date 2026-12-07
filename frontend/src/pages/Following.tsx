import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { BellRing, EyeOff, Heart } from "lucide-react";
import { toast } from "sonner";
import type { FollowedItem } from "@/api/types";
import { EmptyState, ErrorState, SellerTypeBadge, UserAvatar } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/contexts/AuthContext";
import { useFollowing, useFollowToggle, useNotifyPreference } from "@/hooks/use-follows";
import { describeApiError } from "@/lib/api-errors";
import { formatLongDate } from "@/lib/format";
import { sellerPath } from "@/lib/post";

function FollowRow({ item }: { item: FollowedItem }) {
  const { t } = useTranslation();
  const type = item.context_type === "ORGANIZATION" ? "organization" : "provider";
  const { unfollow } = useFollowToggle(type, item.context_id);
  const notify = useNotifyPreference(type, item.context_id);
  const name = item.display_name ?? t("follows.unavailable");
  const onError = (error: unknown) => toast.error(describeApiError(error));
  const pagePath = item.context_type === "ORGANIZATION" ? `/organizations/${item.context_id}/page` : sellerPath("PROVIDER", item.context_id);

  return (
    <li className="flex flex-col gap-3 rounded-2xl border bg-card p-4 shadow-soft sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 items-center gap-3">
        {item.is_available ? (
          <UserAvatar src={item.photo} name={item.display_name} size="md" shape="square" />
        ) : (
          <span className="flex h-12 w-12 items-center justify-center rounded-xl bg-muted text-muted-foreground">
            <EyeOff className="h-5 w-5" aria-hidden />
          </span>
        )}
        <div className="min-w-0 space-y-1">
          {item.is_available ? (
            <Link to={pagePath} className="block truncate font-semibold hover:underline">
              {name}
            </Link>
          ) : (
            <p className="font-semibold text-muted-foreground">{name}</p>
          )}
          {item.is_available ? (
            <SellerTypeBadge contextType={item.context_type} orgType={item.org_type} compact />
          ) : (
            <p className="text-xs text-muted-foreground">{t("follows.unavailableHint")}</p>
          )}
          <p className="text-xs text-muted-foreground">{t("follows.since", { date: formatLongDate(item.followed_at) })}</p>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        {item.is_available && (
          <div className="flex items-center gap-2">
            <BellRing className="h-4 w-4 text-muted-foreground" aria-hidden />
            <Label htmlFor={`notify-${item.context_id}`} className="text-xs font-normal text-muted-foreground">
              {t("follows.notify")}
            </Label>
            <Switch
              id={`notify-${item.context_id}`}
              aria-label={t("follows.notifyAria", { name })}
              checked={item.notify_posts}
              disabled={notify.isPending}
              onCheckedChange={(value) => notify.mutate(value, { onError })}
            />
          </div>
        )}
        <Button
          variant="outline"
          size="sm"
          disabled={unfollow.isPending}
          aria-label={t("follows.unfollowAria", { name })}
          onClick={() => unfollow.mutate(undefined, { onError })}
        >
          {t("follows.unfollow")}
        </Button>
      </div>
    </li>
  );
}

/** « Mes abonnements » : les pages suivies, avec le réglage des notifications et le désabonnement. */
const Following = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const following = useFollowing();

  return (
    <AppShell>
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-extrabold md:text-3xl">{t("follows.title")}</h1>
        <p className="text-sm text-muted-foreground">{t("follows.description")}</p>
      </header>
      {!isAuthenticated ? (
        <EmptyState
          icon={Heart}
          title={t("follows.loginRequired")}
          action={
            <Button asChild>
              <Link to="/login">{t("follows.login")}</Link>
            </Button>
          }
        />
      ) : following.isLoading ? (
        <div className="space-y-3" role="status" aria-busy>
          <span className="sr-only">{t("states.loading")}</span>
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-20 w-full rounded-2xl" />
          ))}
        </div>
      ) : following.isError ? (
        <ErrorState onRetry={() => void following.refetch()} isRetrying={following.isRefetching} />
      ) : following.data.items.length === 0 ? (
        <EmptyState
          icon={Heart}
          title={t("follows.empty")}
          description={t("follows.emptyHint")}
          action={
            <Button asChild variant="outline">
              <Link to="/businesses">{t("follows.discover")}</Link>
            </Button>
          }
        />
      ) : (
        <>
          <ul aria-label={t("follows.list")} className="space-y-3">
            {following.data.items.map((item) => (
              <FollowRow key={`${item.context_type}:${item.context_id}`} item={item} />
            ))}
          </ul>
          {following.hasNextPage && (
            <div className="mt-4 text-center">
              <Button variant="outline" disabled={following.isFetchingNextPage} onClick={() => void following.fetchNextPage()}>
                {t("follows.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </AppShell>
  );
};

export default Following;

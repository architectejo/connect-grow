import { useTranslation } from "react-i18next";
import { MessageSquareText, Star } from "lucide-react";
import type { Uuid } from "@/api/types";
import { EmptyState, ErrorState } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useSellerReviews } from "@/hooks/use-organization-page";
import { formatLongDate } from "@/lib/format";

/** Onglet Avis : avis du vendeur (note du contexte, jamais un score universel), paginés. */
export function ReviewsTab({ orgId }: { orgId: Uuid }) {
  const { t } = useTranslation();
  const reviews = useSellerReviews(orgId);

  if (reviews.isLoading) {
    return (
      <div className="space-y-3" role="status" aria-busy>
        <span className="sr-only">{t("states.loading")}</span>
        {[0, 1].map((i) => (
          <Skeleton key={i} className="h-24 w-full rounded-2xl" />
        ))}
      </div>
    );
  }
  if (reviews.isError) return <ErrorState onRetry={() => void reviews.refetch()} isRetrying={reviews.isRefetching} />;
  if (reviews.data.items.length === 0) return <EmptyState icon={MessageSquareText} title={t("orgPage.reviews.empty")} />;

  return (
    <div className="space-y-3">
      <ul aria-label={t("orgPage.reviews.title")} className="space-y-3">
        {reviews.data.items.map((review) => (
          <li key={review.id} className="rounded-2xl border bg-card p-4 shadow-soft">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-semibold">{review.user_name}</p>
              <span role="img" aria-label={t("orgPage.reviews.ratingAria", { value: review.seller_rating })} className="inline-flex items-center gap-0.5">
                {[1, 2, 3, 4, 5].map((n) => (
                  <Star key={n} aria-hidden className={n <= review.seller_rating ? "h-4 w-4 fill-sun text-sun" : "h-4 w-4 text-muted-foreground/40"} />
                ))}
              </span>
            </div>
            <time dateTime={review.created_at} className="text-xs text-muted-foreground">
              {formatLongDate(review.created_at)}
            </time>
            {review.content && <p className="mt-2 whitespace-pre-line text-sm">{review.content}</p>}
            {review.reply_content && (
              <div className="mt-3 rounded-lg bg-muted/60 p-3 text-sm">
                <p className="mb-1 text-xs font-semibold">{t("orgPage.reviews.replyTitle")}</p>
                <p className="whitespace-pre-line">{review.reply_content}</p>
              </div>
            )}
          </li>
        ))}
      </ul>
      {reviews.hasNextPage && (
        <div className="text-center">
          <Button variant="outline" disabled={reviews.isFetchingNextPage} onClick={() => void reviews.fetchNextPage()}>
            {t("orgPage.reviews.loadMore")}
          </Button>
        </div>
      )}
    </div>
  );
}

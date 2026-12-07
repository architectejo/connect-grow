import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { AccessDenied, EmptyState, ErrorState } from "@/components/common";
import { apiErrorMessage, httpStatus } from "@/lib/errors";

export function StatsSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-28 rounded-2xl" />
        ))}
      </div>
      <Skeleton className="h-64 rounded-2xl" />
    </div>
  );
}

export function StatsDenied() {
  const { t } = useTranslation();
  return (
    <AccessDenied
      title={t("statsPage.states.deniedTitle")}
      description={t("statsPage.states.deniedText")}
      action={
        <Button asChild className="min-h-11">
          <Link to="/profiles">{t("statsPage.states.changeProfile")}</Link>
        </Button>
      }
    />
  );
}

/** Refus (403), élément absent (404) ou erreur à réessayer : jamais d'écran blanc. */
export function StatsError({ error, onRetry, isRetrying }: { error: unknown; onRetry: () => void; isRetrying: boolean }) {
  const { t } = useTranslation();
  const status = httpStatus(error);
  if (status === 403) return <StatsDenied />;
  if (status === 404) return <EmptyState title={t("statsPage.states.notFoundTitle")} description={t("statsPage.states.notFoundText")} />;
  return (
    <ErrorState
      title={t("statsPage.states.error")}
      description={status === 429 ? apiErrorMessage(error) : undefined}
      onRetry={onRetry}
      isRetrying={isRetrying}
    />
  );
}

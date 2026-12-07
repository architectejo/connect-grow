import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Briefcase, Loader2 } from "lucide-react";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { ApplicationCard } from "@/components/jobs/ApplicationCard";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useMyApplications } from "@/hooks/use-jobs";
import { useOnlineStatus } from "@/hooks/use-online-status";

/** Mes candidatures : statut et retrait. Toujours lues sur le serveur (jamais en cache hors ligne). */
const MyApplications = () => {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { data: applications = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useMyApplications();

  return (
    <AccountShell>
      <PageHeader eyebrow={t("jobs.eyebrow")} title={t("jobs.mine.title")} description={t("jobs.mine.description")} />
      {isLoading ? (
        <div className="space-y-4" aria-busy="true">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-36 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : applications.length === 0 ? (
        <EmptyState
          icon={Briefcase}
          title={t("jobs.mine.empty")}
          description={t("jobs.mine.emptyHint")}
          action={
            <Button asChild>
              <Link to="/jobs">{t("jobs.mine.discover")}</Link>
            </Button>
          }
        />
      ) : (
        <>
          <ul className="space-y-4">
            {applications.map((application) => (
              <ApplicationCard key={application.id} application={application} online={online} />
            ))}
          </ul>
          {hasNextPage && (
            <div className="mt-8 flex justify-center">
              <Button variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
                {isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                {t("jobs.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </AccountShell>
  );
};

export default MyApplications;

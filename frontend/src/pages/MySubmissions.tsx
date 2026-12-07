import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { FileText, Loader2 } from "lucide-react";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { AccountShell } from "@/components/layout/AccountShell";
import { SubmissionReceipt } from "@/components/tenders/SubmissionReceipt";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useMySubmissions } from "@/hooks/use-tenders";

/** Soumissions du profil actif (organisation ou prestataire). Jamais en cache hors ligne. */
const MySubmissions = () => {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { active } = useActiveContext();
  const personal = active.type === "USER";
  const query = useMySubmissions();

  let body;
  if (personal) {
    body = (
      <EmptyState
        icon={FileText}
        title={t("tenders.mine.personalTitle")}
        description={t("tenders.bid.contextRequired")}
        action={
          <Button asChild variant="outline">
            <Link to="/profiles">{t("context.myProfiles")}</Link>
          </Button>
        }
      />
    );
  } else if (query.isLoading) {
    body = (
      <div className="space-y-4" aria-busy="true">
        {Array.from({ length: 2 }, (_, i) => (
          <Skeleton key={i} className="h-48 rounded-2xl" />
        ))}
      </div>
    );
  } else if (query.isError) {
    body = <ErrorState onRetry={() => query.refetch()} isRetrying={query.isFetching} />;
  } else if ((query.data?.length ?? 0) === 0) {
    body = (
      <EmptyState
        icon={FileText}
        title={t("tenders.mine.empty")}
        description={t("tenders.mine.emptyHint")}
        action={
          <Button asChild>
            <Link to="/tenders">{t("tenders.mine.discover")}</Link>
          </Button>
        }
      />
    );
  } else {
    body = (
      <>
        <ul className="space-y-4">
          {query.data?.map((submission) => (
            <li key={submission.id} className="space-y-2">
              <p className="text-sm font-semibold">
                <Link to={`/tenders/${submission.tender.id}`} className="hover:underline">
                  {submission.tender.reference} · {submission.tender.title}
                </Link>
              </p>
              <SubmissionReceipt submission={submission} online={online} />
            </li>
          ))}
        </ul>
        {query.hasNextPage && (
          <div className="mt-8 flex justify-center">
            <Button variant="outline" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
              {query.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
              {t("tenders.loadMore")}
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <AccountShell>
      <PageHeader
        eyebrow={t("tenders.eyebrow")}
        title={t("tenders.mine.title")}
        description={personal ? undefined : t("tenders.mine.description", { name: active.name })}
      />
      {body}
    </AccountShell>
  );
};

export default MySubmissions;

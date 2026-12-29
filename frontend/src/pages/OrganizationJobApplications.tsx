import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Download, Loader2, Users } from "lucide-react";
import type { ApplicationStatus, OrganizationInternal, OrgJobApplication } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { Pill } from "@/components/recruitment/Pill";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useOrgApplications, useSetApplicationStatus } from "@/hooks/use-jobs";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { usePrivateDownload } from "@/hooks/use-private-download";
import { formatRelativeDate } from "@/lib/format";
import { APPLICATION_STATUSES, APPLICATION_TONE, downloadErrorMessage, recruitmentErrorMessage } from "@/lib/recruitment";

const SELECT_CLASS =
  "h-10 rounded-xl border bg-card px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

type EditableStatus = Exclude<ApplicationStatus, "WITHDRAWN">;

/** Une candidature : nom du candidat SEULEMENT (jamais de téléphone ni d'e-mail), message, statut, CV. */
function ApplicationRow({ orgId, offerId, application, online, canManage }: { orgId: string; offerId: string; application: OrgJobApplication; online: boolean; canManage: boolean }) {
  const { t } = useTranslation();
  const setStatus = useSetApplicationStatus(orgId, offerId);
  const download = usePrivateDownload();
  const [error, setError] = useState<string>();

  return (
    <li className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-lg font-bold">{application.candidate_name}</h3>
        <Pill tone={APPLICATION_TONE[application.status]}>{t(`jobs.status.${application.status}`)}</Pill>
      </div>
      <p className="text-sm text-muted-foreground">{t("jobs.org.receivedOn", { date: formatRelativeDate(application.created_at) })}</p>
      {application.message && <p className="whitespace-pre-line rounded-xl bg-secondary/50 p-3 text-sm">{application.message}</p>}
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-end gap-3">
        {canManage && (
          <div className="space-y-1">
            <Label htmlFor={`status-${application.id}`} className="text-xs">
              {t("jobs.org.changeStatus")}
            </Label>
            <select
              id={`status-${application.id}`}
              className={SELECT_CLASS}
              value={application.status}
              disabled={!online || setStatus.isPending}
              onChange={(event) => {
                setError(undefined);
                setStatus.mutate({ id: application.id, status: event.target.value as EditableStatus }, { onError: (err) => setError(recruitmentErrorMessage(t, err)) });
              }}
            >
              {APPLICATION_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {t(`jobs.status.${status}`)}
                </option>
              ))}
            </select>
          </div>
        )}
        {application.cv_url && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!online || download.isPending}
            onClick={() => {
              setError(undefined);
              download.mutate(
                { url: application.cv_url as string, filename: `cv-${application.id.slice(0, 8)}.pdf` },
                { onError: (err) => setError(downloadErrorMessage(t, err)) },
              );
            }}
          >
            {download.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}
            {t("jobs.org.downloadCv")}
          </Button>
        )}
      </div>
    </li>
  );
}

function ApplicationsContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const { offerId } = useParams();
  const online = useOnlineStatus();
  const [filter, setFilter] = useState<ApplicationStatus | "">("");
  // Lire les candidatures et les CV est réservé aux rôles autorisés (job.view_applications) : aucune requête sinon
  const allowed = org.capabilities.includes("job.view_applications");
  const canManage = org.capabilities.includes("job.manage_applications");
  const query = useOrgApplications(org.id, offerId, filter, allowed);

  const back = (
    <Button asChild variant="ghost" size="sm" className="mb-4">
      <Link to={`/organizations/${org.id}/jobs`}>
        <ArrowLeft aria-hidden /> {t("jobs.org.backToOffers")}
      </Link>
    </Button>
  );

  if (!allowed) return <>{back}<AccessDenied description={t("jobs.org.applicationsDenied")} /></>;

  return (
    <>
      {back}
      <PageHeader title={t("jobs.org.applicationsTitle")} description={t("jobs.org.applicationsDescription")} />
      <div className="mb-5 space-y-1">
        <Label htmlFor="applications-filter" className="text-sm font-semibold">
          {t("jobs.org.filterStatus")}
        </Label>
        <select id="applications-filter" className={`${SELECT_CLASS} block`} value={filter} onChange={(e) => setFilter(e.target.value as ApplicationStatus | "")}>
          <option value="">{t("jobs.org.allStatuses")}</option>
          {APPLICATION_STATUSES.map((status) => (
            <option key={status} value={status}>
              {t(`jobs.status.${status}`)}
            </option>
          ))}
        </select>
      </div>
      {query.isLoading ? (
        <div className="space-y-4" aria-busy="true">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-32 rounded-2xl" />
          ))}
        </div>
      ) : query.isError ? (
        <ErrorState
          description={recruitmentErrorMessage(t, query.error, "recruitment.errors.loadFailed")}
          onRetry={() => query.refetch()}
          isRetrying={query.isFetching}
        />
      ) : (query.data?.applications.length ?? 0) === 0 ? (
        <EmptyState icon={Users} title={t("jobs.org.noApplications")} description={t("jobs.org.noApplicationsHint")} />
      ) : (
        <>
          <p className="mb-3 text-sm text-muted-foreground" aria-live="polite">
            {t("jobs.org.applicationsCount", { count: query.data?.count ?? 0 })}
          </p>
          <ul className="space-y-4">
            {query.data?.applications.map((application) => (
              <ApplicationRow key={application.id} orgId={org.id} offerId={offerId ?? ""} application={application} online={online} canManage={canManage} />
            ))}
          </ul>
          {query.hasNextPage && (
            <div className="mt-8 flex justify-center">
              <Button variant="outline" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
                {query.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                {t("jobs.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </>
  );
}

const OrganizationJobApplications = () => <OrganizationPage section="jobs">{(org) => <ApplicationsContent org={org} />}</OrganizationPage>;

export default OrganizationJobApplications;

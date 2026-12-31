import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Briefcase, Loader2, Megaphone, Plus } from "lucide-react";
import { toast } from "sonner";
import type { JobStatus, ManagedJobOffer, OrganizationInternal } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { SharePrompt, type Publication } from "@/components/common/SharePrompt";
import { JobForm } from "@/components/jobs/JobForm";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { Pill } from "@/components/recruitment/Pill";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useOptionalActiveContext } from "@/contexts/ActiveContextContext";
import { useCreateJobOffer, useOrgJobOffers, useUpdateJobOffer } from "@/hooks/use-jobs";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { billingAccess } from "@/lib/billing";
import { formatDeadline, recruitmentErrorMessage } from "@/lib/recruitment";

const STATUS_TONE: Record<JobStatus, string> = {
  DRAFT: "bg-muted text-muted-foreground",
  PUBLISHED: "bg-success/10 text-success",
  CLOSED: "bg-warning/15 text-foreground",
};

type Mode = { kind: "list" } | { kind: "form"; offer?: ManagedJobOffer };

interface OfferRowProps {
  org: OrganizationInternal;
  offer: ManagedJobOffer;
  online: boolean;
  onEdit: (offer: ManagedJobOffer) => void;
  onPublished: (offer: ManagedJobOffer) => void;
}

function OfferRow({ org, offer, online, onEdit, onPublished }: OfferRowProps) {
  const { t } = useTranslation();
  const update = useUpdateJobOffer(org.id);
  const [confirmClose, setConfirmClose] = useState(false);
  const [error, setError] = useState<string>();
  const canEdit = org.capabilities.includes("job.edit");
  const canWithdraw = org.capabilities.includes("job.withdraw");
  // Publier ou rouvrir demande de modifier ET de publier
  const canSetPublished = canEdit && org.capabilities.includes("job.publish");
  const canReadApplications = org.capabilities.includes("job.view_applications");
  // Promouvoir : offre ouverte, droit `job.edit` et achat au nom de cette organisation (profil actif)
  const active = useOptionalActiveContext()?.active;
  const canPromote =
    canEdit && offer.status === "PUBLISHED" && offer.is_open &&
    active?.type === "ORGANIZATION" && active.id === org.id && billingAccess(active).canBuy;

  const setStatus = (status: JobStatus) => {
    setError(undefined);
    update.mutate(
      // Publier ou rouvrir : la date limite est celle de l'offre (le serveur refuse une date passée : champ `deadline`)
      { id: offer.id, body: { status } },
      {
        onSuccess: (saved) => {
          toast.success(t(status === "CLOSED" ? "jobs.org.closedToast" : "jobs.org.publishedToast"));
          if (status === "PUBLISHED") onPublished(saved);
        },
        onError: (err) => setError(recruitmentErrorMessage(t, err)),
      },
    );
  };

  return (
    <li className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={STATUS_TONE[offer.status]}>{t(`jobs.org.status.${offer.status}`)}</Pill>
        <Pill tone="bg-primary/10 text-primary">{offer.contract_type_label}</Pill>
      </div>
      <h3 className="text-lg font-bold leading-snug">{offer.title}</h3>
      <p className="text-sm text-muted-foreground">
        {t("jobs.deadlineOn", { date: formatDeadline(offer.deadline, t("recruitment.at")) })} · {t("jobs.org.applicationsCount", { count: offer.applications_count })}
      </p>
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {canReadApplications && (
          <Button asChild variant="outline" size="sm">
            <Link to={`/organizations/${org.id}/jobs/${offer.id}/applications`}>{t("jobs.org.applications")}</Link>
          </Button>
        )}
        {canEdit && (
          <Button type="button" variant="outline" size="sm" disabled={!online || update.isPending} onClick={() => onEdit(offer)}>
            {t("jobs.org.edit")}
          </Button>
        )}
        {canPromote && (
          <Button asChild variant="outline" size="sm">
            <Link to={`/promote/job/${offer.id}`} aria-label={t("pay.promote.actionNamed", { title: offer.title })}>
              <Megaphone aria-hidden /> {t("pay.promote.action")}
            </Link>
          </Button>
        )}
        {canWithdraw && offer.status === "PUBLISHED" && (
          <Button type="button" variant="ghost" size="sm" disabled={!online || update.isPending} onClick={() => setConfirmClose(true)}>
            {t("jobs.org.close")}
          </Button>
        )}
        {canSetPublished && offer.status !== "PUBLISHED" && (
          <Button type="button" variant="ghost" size="sm" disabled={!online || update.isPending} onClick={() => setStatus("PUBLISHED")}>
            {update.isPending && <Loader2 className="animate-spin" aria-hidden />}
            {offer.status === "DRAFT" ? t("jobs.org.publish") : t("jobs.org.reopen")}
          </Button>
        )}
      </div>
      <AlertDialog open={confirmClose} onOpenChange={setConfirmClose}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("jobs.org.closeTitle")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("jobs.org.closeDescription")}
              {org.restricted_capabilities?.includes("job.publish") && ` ${t("jobs.org.closeBlocked")}`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => setStatus("CLOSED")}>{t("jobs.org.close")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </li>
  );
}

function JobsContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const [mode, setMode] = useState<Mode>({ kind: "list" });
  const list = useOrgJobOffers(org.id);
  const create = useCreateJobOffer(org.id);
  const update = useUpdateJobOffer(org.id);
  const canPublish = org.capabilities.includes("job.publish");
  // Offre qui vient d'être publiée : le partage est proposé (CDC 3.8)
  const [published, setPublished] = useState<Publication | null>(null);
  const proposeShare = ({ id, title }: ManagedJobOffer) => setPublished({ kind: "job", id, title });
  const openEdit = (offer: ManagedJobOffer) => {
    create.reset();
    update.reset();
    setMode({ kind: "form", offer });
  };

  if (mode.kind === "form") {
    const editing = mode.offer;
    return (
      <>
        <PageHeader title={editing ? t("jobs.org.editTitle") : t("jobs.org.newTitle")} />
        <JobForm
          orgId={org.id}
          offer={editing}
          isPending={create.isPending || update.isPending}
          error={editing ? update.error : create.error}
          onCancel={() => setMode({ kind: "list" })}
          onSubmit={(body) => {
            const done = () => {
              toast.success(t("jobs.org.savedToast"));
              setMode({ kind: "list" });
            };
            if (editing) update.mutate({ id: editing.id, body: { ...body, status: undefined } }, { onSuccess: done });
            else
              create.mutate(body, {
                onSuccess: (saved) => {
                  done();
                  if (saved.status === "PUBLISHED") proposeShare(saved);
                },
              });
          }}
        />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={t("jobs.org.title")}
        description={t("jobs.org.description")}
        actions={
          canPublish && (
            <Button
              type="button"
              disabled={!online}
              onClick={() => {
                create.reset();
                setMode({ kind: "form" });
              }}
            >
              <Plus aria-hidden /> {t("jobs.org.new")}
            </Button>
          )
        }
      />
      {list.isLoading ? (
        <div className="space-y-4" aria-busy="true">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-36 rounded-2xl" />
          ))}
        </div>
      ) : list.isError ? (
        <ErrorState onRetry={() => list.refetch()} isRetrying={list.isFetching} />
      ) : (list.data?.length ?? 0) === 0 ? (
        <EmptyState icon={Briefcase} title={t("jobs.org.empty")} description={t("jobs.org.emptyHint")} />
      ) : (
        <>
          <ul className="space-y-4">{list.data?.map((offer) => <OfferRow key={offer.id} org={org} offer={offer} online={online} onEdit={openEdit} onPublished={proposeShare} />)}</ul>
          {list.hasNextPage && (
            <div className="mt-8 flex justify-center">
              <Button variant="outline" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                {list.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                {t("jobs.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
      <SharePrompt publication={published} onClose={() => setPublished(null)} />
    </>
  );
}

const OrganizationJobs = () => {
  const { t } = useTranslation();
  return (
    <OrganizationPage section="jobs">
      {(org) =>
        org.capabilities.includes("job.view_internal") ? <JobsContent org={org} /> : <AccessDenied description={t("recruitment.noAccess")} />
      }
    </OrganizationPage>
  );
};

export default OrganizationJobs;

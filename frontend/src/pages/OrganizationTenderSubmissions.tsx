import { useId, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Download, Loader2, Lock, Trophy } from "lucide-react";
import { toast } from "sonner";
import type { ManagedTender, OpenedSubmission, OrganizationInternal } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { Pill } from "@/components/recruitment/Pill";
import { UnreadableHint } from "@/components/tenders/UnreadableHint";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useAwardTender, useOrgSubmissions, useOrgTender } from "@/hooks/use-tenders";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { usePrivateDownload } from "@/hooks/use-private-download";
import { TENDER_TONE, downloadErrorMessage, formatDeadline, recruitmentErrorMessage, sealedInfo } from "@/lib/recruitment";
import { isUnreadable, submissionDownloadErrorMessage, submissionPrice } from "@/lib/tender-submissions";

function SubmissionRow({ submission, tender, online, onAward }: { submission: OpenedSubmission; tender: ManagedTender; online: boolean; onAward: (s: OpenedSubmission) => void }) {
  const { t } = useTranslation();
  const download = usePrivateDownload();
  const [error, setError] = useState<string>();
  const hintId = useId();
  const awardBlockedId = useId();
  // Contenu illisible (ECA-02) : montant, note et document indisponibles ; le reste de la ligne est inchangé
  const unreadable = isUnreadable(submission);
  // Ni classement ni note : l'ordre est celui du dépôt
  const canAward = tender.status === "CLOSED";
  return (
    <li className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-lg font-bold">{submission.bidder.name}</h3>
        {submission.is_awarded && (
          <Pill tone="bg-primary/10 text-primary">
            <Trophy className="h-3.5 w-3.5" aria-hidden /> {t("tenders.org.awardedBadge")}
          </Pill>
        )}
      </div>
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-muted-foreground">{t("tenders.receipt.reference")}</dt>
          <dd className="font-mono font-semibold">{submission.receipt_reference}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">{t("tenders.receipt.amount")}</dt>
          <dd className="font-semibold">{unreadable ? t("tenders.unreadable.title") : submissionPrice(submission)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">{t("tenders.receipt.submittedAt")}</dt>
          <dd>{formatDeadline(submission.submitted_at, t("recruitment.at"))}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-muted-foreground">{t("tenders.receipt.fingerprint")}</dt>
          <dd className="break-all font-mono text-xs">{submission.document_sha256}</dd>
        </div>
        {!unreadable && submission.note && (
          <div className="sm:col-span-2">
            <dt className="text-muted-foreground">{t("tenders.receipt.note")}</dt>
            <dd className="whitespace-pre-line">{submission.note}</dd>
          </div>
        )}
      </dl>
      {unreadable && <UnreadableHint id={hintId} />}
      {/* Émetteur seulement : une soumission illisible ne peut pas être attribuée (montant et document inconnus) */}
      {unreadable && canAward && (
        <p id={awardBlockedId} className="text-sm text-muted-foreground">
          {t("tenders.unreadable.awardBlocked")}
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!online || download.isPending || unreadable}
          aria-describedby={unreadable ? hintId : undefined}
          onClick={() => {
            setError(undefined);
            download.mutate(
              { url: submission.document_url, filename: `${submission.receipt_reference}.pdf` },
              { onError: (err) => void submissionDownloadErrorMessage(t, err).then(setError, () => setError(downloadErrorMessage(t, err))) },
            );
          }}
        >
          {download.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}
          {t("tenders.receipt.download")}
        </Button>
        {canAward && (
          <Button
            type="button"
            size="sm"
            disabled={!online || unreadable}
            aria-describedby={unreadable ? `${hintId} ${awardBlockedId}` : undefined}
            onClick={() => onAward(submission)}
          >
            <Trophy aria-hidden /> {t("tenders.org.award")}
          </Button>
        )}
      </div>
    </li>
  );
}

function SubmissionsContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const { tenderId } = useParams();
  const online = useOnlineStatus();
  const allowed = org.capabilities.includes("contact.manage_channels");
  const tender = useOrgTender(org.id, tenderId);
  const submissions = useOrgSubmissions(org.id, tenderId, allowed);
  const award = useAwardTender(org.id, tenderId ?? "");
  const [target, setTarget] = useState<OpenedSubmission | null>(null);
  const [publish, setPublish] = useState(true);
  const [awardError, setAwardError] = useState<string>();

  const back = (
    <Button asChild variant="ghost" size="sm" className="mb-4">
      <Link to={`/organizations/${org.id}/tenders`}>
        <ArrowLeft aria-hidden /> {t("tenders.org.backToTenders")}
      </Link>
    </Button>
  );
  if (!allowed) {
    return (
      <>
        {back}
        <AccessDenied description={t("tenders.org.submissionsDenied")} />
      </>
    );
  }

  const sealed = sealedInfo(submissions.error);
  const data = tender.data;
  let body;
  if (tender.isLoading || submissions.isLoading) {
    body = (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-24 rounded-2xl" />
        <Skeleton className="h-24 rounded-2xl" />
      </div>
    );
  } else if (sealed) {
    // Refus normal avant la clôture : seul le nombre est connu. Ni soumissionnaire, ni montant, ni document.
    body = (
      <Alert role="status">
        <Lock className="h-4 w-4" aria-hidden />
        <AlertDescription className="space-y-1">
          <p className="font-semibold">{t("tenders.org.sealedTitle")}</p>
          <p>{t("tenders.org.sealedCount", { count: sealed.submissionsCount })}</p>
          {sealed.closesAt && <p>{t("tenders.org.sealedUntil", { date: formatDeadline(sealed.closesAt, t("recruitment.at")) })}</p>}
        </AlertDescription>
      </Alert>
    );
  } else if (tender.isError || submissions.isError) {
    const error = submissions.isError ? submissions.error : tender.error;
    body = (
      <ErrorState
        description={recruitmentErrorMessage(t, error, "recruitment.errors.loadFailed")}
        onRetry={() => {
          void tender.refetch();
          void submissions.refetch();
        }}
        isRetrying={tender.isFetching || submissions.isFetching}
      />
    );
  } else if ((submissions.data?.submissions.length ?? 0) === 0) {
    body = <EmptyState icon={Lock} title={t("tenders.org.noSubmissions")} description={t("tenders.org.noSubmissionsHint")} />;
  } else {
    body = (
      <>
        <p className="mb-3 text-sm text-muted-foreground" aria-live="polite">
          {t("tenders.org.submissionsCount", { count: submissions.data?.count ?? 0 })} · {t("tenders.org.orderNote")}
        </p>
        <ul className="space-y-4">
          {submissions.data?.submissions.map((submission) =>
            data ? (
              <SubmissionRow
                key={submission.id}
                submission={submission}
                tender={data}
                online={online}
                onAward={(s) => {
                  setAwardError(undefined);
                  setPublish(true);
                  setTarget(s);
                }}
              />
            ) : null,
          )}
        </ul>
        {submissions.hasNextPage && (
          <div className="mt-8 flex justify-center">
            <Button variant="outline" onClick={() => submissions.fetchNextPage()} disabled={submissions.isFetchingNextPage}>
              {submissions.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
              {t("tenders.loadMore")}
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <>
      {back}
      <PageHeader
        eyebrow={data?.reference}
        title={data?.title ?? t("tenders.org.submissionsTitle")}
        description={
          data && (
            <span className="inline-flex flex-wrap items-center gap-2">
              <Pill tone={TENDER_TONE[data.status]}>{t(`tenders.status.${data.status}`)}</Pill>
              {t("tenders.closesOn", { date: formatDeadline(data.closes_at, t("recruitment.at")) })}
            </span>
          )
        }
      />
      {awardError && !target && (
        <p role="alert" className="mb-4 text-sm font-medium text-destructive">
          {awardError}
        </p>
      )}
      {body}
      <AlertDialog open={!!target} onOpenChange={(open) => !open && setTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("tenders.org.awardTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("tenders.org.awardDescription", { name: target?.bidder.name ?? "" })}</AlertDialogDescription>
          </AlertDialogHeader>
          <div className="flex items-start gap-3">
            <Checkbox id="award-publish" checked={publish} onCheckedChange={(checked) => setPublish(checked === true)} className="mt-1" />
            <Label htmlFor="award-publish" className="text-sm font-normal leading-relaxed">
              {t("tenders.org.publishWinner")}
            </Label>
          </div>
          {awardError && (
            <p role="alert" className="text-sm font-medium text-destructive">
              {awardError}
            </p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              disabled={award.isPending}
              onClick={(event) => {
                // Le dialogue reste ouvert tant que le serveur n'a pas confirmé l'attribution
                event.preventDefault();
                if (!target) return;
                setAwardError(undefined);
                award.mutate(
                  { submission_id: target.id, publish_winner: publish },
                  {
                    onSuccess: () => {
                      toast.success(t("tenders.org.awarded"));
                      setTarget(null);
                    },
                    onError: (err) => setAwardError(recruitmentErrorMessage(t, err)),
                  },
                );
              }}
            >
              {award.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("tenders.org.award")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

const OrganizationTenderSubmissions = () => <OrganizationPage section="tenders">{(org) => <SubmissionsContent org={org} />}</OrganizationPage>;

export default OrganizationTenderSubmissions;

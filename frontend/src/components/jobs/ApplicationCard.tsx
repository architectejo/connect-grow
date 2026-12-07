import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Download, Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { MyJobApplication } from "@/api/types";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { OrganizationLine } from "@/components/recruitment/OrganizationLine";
import { Pill } from "@/components/recruitment/Pill";
import { useWithdrawApplication } from "@/hooks/use-jobs";
import { usePrivateDownload } from "@/hooks/use-private-download";
import { formatRelativeDate } from "@/lib/format";
import { APPLICATION_TONE, canWithdraw, downloadErrorMessage, recruitmentErrorMessage } from "@/lib/recruitment";

interface ApplicationCardProps {
  application: MyJobApplication;
  /** Sur la fiche de l'offre, le titre n'est pas répété en lien. */
  showOffer?: boolean;
  online: boolean;
}

/** Ma candidature : statut, retrait (efface le CV et le message côté serveur), téléchargement de mon CV. */
export function ApplicationCard({ application, showOffer = true, online }: ApplicationCardProps) {
  const { t } = useTranslation();
  const withdraw = useWithdrawApplication();
  const download = usePrivateDownload();
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string>();

  const doWithdraw = () => {
    setError(undefined);
    withdraw.mutate(application.id, {
      onSuccess: () => toast.success(t("jobs.mine.withdrawn")),
      onError: (err) => setError(recruitmentErrorMessage(t, err)),
    });
  };
  const doDownload = () => {
    if (!application.cv_url) return;
    setError(undefined);
    download.mutate({ url: application.cv_url, filename: `cv-${application.id.slice(0, 8)}.pdf` }, { onError: (err) => setError(downloadErrorMessage(t, err)) });
  };

  return (
    <li className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={APPLICATION_TONE[application.status]}>{t(`jobs.status.${application.status}`)}</Pill>
        <span className="text-sm text-muted-foreground">{t("jobs.mine.sentOn", { date: formatRelativeDate(application.created_at) })}</span>
      </div>
      {showOffer && (
        <h3 className="text-lg font-bold leading-snug">
          <Link to={`/jobs/${application.offer.id}`} className="hover:underline">
            {application.offer.title}
          </Link>
        </h3>
      )}
      {showOffer && <OrganizationLine organization={application.offer.organization} />}
      {application.status_changed_at && (
        <p className="text-sm text-muted-foreground">{t("jobs.mine.changedOn", { date: formatRelativeDate(application.status_changed_at) })}</p>
      )}
      {application.status === "WITHDRAWN" && <p className="text-sm text-muted-foreground">{t("jobs.mine.withdrawnNote")}</p>}
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {application.cv_url && (
          <Button type="button" variant="outline" size="sm" onClick={doDownload} disabled={!online || download.isPending}>
            {download.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}
            {t("jobs.mine.downloadCv")}
          </Button>
        )}
        {canWithdraw(application.status) && (
          <Button type="button" variant="ghost" size="sm" className="text-destructive hover:bg-destructive/10 hover:text-destructive" onClick={() => setConfirm(true)} disabled={!online || withdraw.isPending}>
            {withdraw.isPending && <Loader2 className="animate-spin" aria-hidden />}
            {t("jobs.mine.withdraw")}
          </Button>
        )}
      </div>
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("jobs.mine.withdrawTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("jobs.mine.withdrawDescription")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={doWithdraw}>{t("jobs.mine.withdraw")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </li>
  );
}

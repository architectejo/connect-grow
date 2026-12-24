import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { TenderDetail } from "@/api/types";
import { ErrorState } from "@/components/common";
import { BidForm } from "@/components/tenders/BidForm";
import { SubmissionReceipt } from "@/components/tenders/SubmissionReceipt";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useAuth } from "@/contexts/AuthContext";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useMySubmission, useWithdrawBid } from "@/hooks/use-tenders";
import { loginPath } from "@/lib/auth-paths";
import { recruitmentErrorMessage } from "@/lib/recruitment";
import { isUnreadable } from "@/lib/tender-submissions";

/**
 * Dépôt d'une soumission au nom du PROFIL ACTIF (en-tête X-Context ajouté par le client d'API) : organisation ou
 * prestataire. En profil personnel, aucune requête n'est envoyée (le serveur répondrait `bidder_context_required`).
 */
export function BidderSection({ tender }: { tender: TenderDetail }) {
  const { t } = useTranslation();
  const location = useLocation();
  const online = useOnlineStatus();
  const { isAuthenticated } = useAuth();
  const { active } = useActiveContext();
  const personal = active.type === "USER";
  const mine = useMySubmission(tender.id, !personal);
  const withdraw = useWithdrawBid(tender.id);
  const [replacing, setReplacing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string>();

  if (tender.submission_mode === "OFFLINE") {
    return (
      <section aria-labelledby="offline-title" className="space-y-2">
        <h2 id="offline-title" className="text-xl font-bold">
          {t("tenders.offline.title")}
        </h2>
        <p className="text-sm text-muted-foreground">{t("tenders.offline.hint")}</p>
        <p className="whitespace-pre-line text-sm">{tender.offline_instructions}</p>
      </section>
    );
  }
  if (!isAuthenticated) {
    return (
      <Alert>
        <AlertDescription className="flex flex-wrap items-center gap-3">
          {t("tenders.bid.loginRequired")}
          <Button asChild size="sm">
            <Link to={loginPath(location.pathname)}>{t("nav.login")}</Link>
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
  if (personal) {
    return (
      <Alert>
        <AlertDescription className="flex flex-wrap items-center gap-3">
          {t("tenders.bid.contextRequired")}
          <Button asChild size="sm" variant="outline">
            <Link to="/profiles">{t("context.myProfiles")}</Link>
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
  if (mine.isLoading) return <Skeleton className="h-40 w-full rounded-2xl" />;
  if (mine.isError) return <ErrorState description={t("tenders.bid.loadError")} onRetry={() => mine.refetch()} isRetrying={mine.isFetching} />;

  const submission = mine.data;
  const open = tender.is_open;

  if (submission && !replacing) {
    return (
      <section aria-labelledby="my-bid" className="space-y-3">
        <p id="my-bid" className="text-sm text-muted-foreground">
          {t("tenders.bid.asBidder", { name: active.name })}
        </p>
        <SubmissionReceipt
          submission={submission}
          online={online}
          headingLevel={2}
          actions={
            open && (
              <>
                <Button type="button" variant="outline" size="sm" disabled={!online || withdraw.isPending} onClick={() => setReplacing(true)}>
                  {t("tenders.bid.replace")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                  disabled={!online || withdraw.isPending}
                  onClick={() => setConfirm(true)}
                >
                  {withdraw.isPending && <Loader2 className="animate-spin" aria-hidden />}
                  {t("tenders.bid.withdraw")}
                </Button>
              </>
            )
          }
        />
        {/* Soumission illisible (ECA-02) encore remplaçable : l'organisation ne pourra pas la lire telle quelle */}
        {open && isUnreadable(submission) && <p className="text-sm font-medium">{t("tenders.unreadable.replaceBeforeClose")}</p>}
        {error && (
          <p role="alert" className="text-sm font-medium text-destructive">
            {error}
          </p>
        )}
        {!open && <p className="text-sm text-muted-foreground">{t("tenders.bid.lockedAfterClose")}</p>}
        <AlertDialog open={confirm} onOpenChange={setConfirm}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>{t("tenders.bid.withdrawTitle")}</AlertDialogTitle>
              <AlertDialogDescription>{t("tenders.bid.withdrawDescription")}</AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
              <AlertDialogAction
                onClick={() => {
                  setError(undefined);
                  withdraw.mutate(undefined, {
                    onSuccess: () => toast.success(t("tenders.bid.withdrawn")),
                    onError: (err) => setError(recruitmentErrorMessage(t, err)),
                  });
                }}
              >
                {t("tenders.bid.withdraw")}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </section>
    );
  }

  if (!open) {
    return (
      <Alert>
        <AlertDescription>{t("tenders.bid.closed")}</AlertDescription>
      </Alert>
    );
  }
  return <BidForm tender={tender} bidderName={active.name} existing={submission} onDone={() => setReplacing(false)} />;
}

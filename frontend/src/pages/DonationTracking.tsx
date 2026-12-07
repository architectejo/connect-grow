import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CheckCircle2, Clock, RefreshCw } from "lucide-react";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { PaymentPanel, Receipt } from "@/components/billing/Status";
import { DonationStatusBadge } from "@/components/giving/badges";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDonationTracking } from "@/hooks/use-campaigns";
import { httpStatus } from "@/lib/errors";
import { formatDateTime, formatPrice } from "@/lib/format";
import { campaignPath, isDonationConfirmed, isDonationFinalizing } from "@/lib/giving";

function Tracking({ id }: { id: string }) {
  const { t } = useTranslation();
  const { query, timedOut, resume } = useDonationTracking(id);
  const donation = query.data;

  if (query.isLoading) return <Skeleton className="h-64 rounded-2xl" />;
  if (query.isError && httpStatus(query.error) === 404) {
    return (
      <AccessDenied
        title={t("giving.errors.not_found")}
        description={t("campaigns.mine.emptyHint")}
        action={<Button asChild variant="outline"><Link to="/campaigns/donations">{t("campaigns.donation.seeAll")}</Link></Button>}
      />
    );
  }
  if (query.isError && !donation) return <ErrorState onRetry={resume} isRetrying={query.isFetching} />;
  if (!donation) return null;

  const amount = formatPrice(donation.amount, donation.currency);
  const confirmed = isDonationConfirmed(donation.status);
  const finalizing = isDonationFinalizing(donation);
  const reason = donation.status_reason || "";
  const reasonKey = `campaigns.donation.reason.${reason}`;

  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageHeader eyebrow={t("campaigns.donation.eyebrow")} title={donation.campaign.title} className="mb-2" />

      <section className="rounded-2xl border bg-card p-5 shadow-soft">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <DonationStatusBadge status={donation.status} />
        </div>
        <dl className="space-y-2 text-sm">
          <div className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{t("campaigns.donation.amount")}</dt>
            <dd className="text-right font-display font-bold tabular-nums">{amount}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{t("campaigns.donation.campaign")}</dt>
            <dd className="text-right font-medium">{donation.campaign.organization.display_name}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="sr-only">{t("giving.anonymousDonor")}</dt>
            <dd className="font-medium">{donation.anonymous ? t("campaigns.donation.anonymous") : t("campaigns.donation.named")}</dd>
          </div>
          {donation.message && (
            <div className="flex justify-between gap-4">
              <dt className="text-muted-foreground">{t("campaigns.donation.message")}</dt>
              <dd className="max-w-[60%] whitespace-pre-line text-right">{donation.message}</dd>
            </div>
          )}
        </dl>
        <p className="mt-3 text-xs text-muted-foreground">
          {t("campaigns.donation.createdAt", { date: formatDateTime(donation.created_at) })}
          {donation.confirmed_at && ` · ${t("campaigns.donation.confirmedAt", { date: formatDateTime(donation.confirmed_at) })}`}
        </p>
      </section>

      {donation.status === "PENDING_PAYMENT" && (
        <>
          {finalizing ? (
            <div role="status" aria-live="polite" className="flex items-start gap-3 rounded-2xl bg-muted p-5">
              <Clock className="mt-0.5 h-6 w-6 shrink-0" aria-hidden />
              <div>
                <p className="font-bold">{t("campaigns.donation.finalizingTitle")}</p>
                <p className="text-sm">{t("campaigns.donation.finalizingText")}</p>
              </div>
            </div>
          ) : donation.payment ? (
            <PaymentPanel payment={donation.payment} />
          ) : (
            <div role="status" aria-live="polite" className="rounded-2xl bg-muted p-5">
              <p className="font-bold">{t("campaigns.donation.pendingTitle")}</p>
            </div>
          )}
          <Alert>
            <AlertDescription>{t("campaigns.donation.pendingText")}</AlertDescription>
          </Alert>
          {query.isError && <p className="text-sm text-muted-foreground">{t("pay.track.stale")}</p>}
          {timedOut && (
            <Alert>
              <AlertDescription className="space-y-2">
                <p>{t("pay.track.timedOut")}</p>
                <Button type="button" variant="outline" size="sm" onClick={resume}>
                  <RefreshCw aria-hidden /> {t("pay.track.refresh")}
                </Button>
              </AlertDescription>
            </Alert>
          )}
        </>
      )}

      {confirmed && (
        <div role="status" aria-live="polite" className="flex items-start gap-3 rounded-2xl bg-success/10 p-5 text-success">
          <CheckCircle2 className="mt-0.5 h-6 w-6 shrink-0" aria-hidden />
          <div>
            <p className="font-bold">{t("campaigns.donation.confirmedTitle")}</p>
            <p className="text-sm text-foreground">{t("campaigns.donation.confirmedText", { amount })}</p>
          </div>
        </div>
      )}

      {donation.status === "CANCELLED" && (
        <>
          {donation.payment && <PaymentPanel payment={donation.payment} />}
          <Alert variant="destructive" role="alert">
            <AlertDescription className="space-y-1">
              <p className="font-semibold">{t("campaigns.donation.cancelledTitle")}</p>
              <p>{reason === "payment_closed" || reason === "no_payment" ? t(reasonKey) : t("campaigns.donation.reasonDefault")}</p>
            </AlertDescription>
          </Alert>
        </>
      )}

      {donation.status === "REFUNDED" && (
        <Alert role="status">
          <AlertDescription className="space-y-1">
            <p className="font-semibold">{t("campaigns.donation.refundedTitle")}</p>
            <p>{t("campaigns.donation.refundedText")}</p>
          </AlertDescription>
        </Alert>
      )}

      {confirmed && donation.payment && (
        <>
          <Receipt payment={donation.payment} />
          <p className="text-xs text-muted-foreground">{t("campaigns.donation.receiptNote")}</p>
        </>
      )}

      <div className="flex flex-col gap-2 sm:flex-row">
        {donation.status === "CANCELLED" && donation.campaign.status === "ACTIVE" && (
          <Button asChild className="min-h-11">
            <Link to={campaignPath(donation.campaign.id)}>{t("campaigns.donation.retry")}</Link>
          </Button>
        )}
        <Button asChild variant="outline" className="min-h-11">
          <Link to={campaignPath(donation.campaign.id)}>{t("campaigns.donation.viewCampaign")}</Link>
        </Button>
        <Button asChild variant="outline" className="min-h-11">
          <Link to="/campaigns/donations">{t("campaigns.donation.seeAll")}</Link>
        </Button>
      </div>
    </div>
  );
}

const DonationTracking = () => {
  const { id = "" } = useParams();
  return (
    <AccountShell>
      <Tracking key={id} id={id} />
    </AccountShell>
  );
};

export default DonationTracking;

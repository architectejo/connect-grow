import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Loader2, RefreshCw } from "lucide-react";
import type { Currency, PaymentInput, ServiceSubscription } from "@/api/types";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { PaymentPanel, Receipt } from "@/components/billing/Status";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { ChargeStatusBadge, SubscriptionStatusBadge } from "@/components/giving/badges";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCancelSubscription, useRenewSubscription, useSubscriptionTracking } from "@/hooks/use-subscriptions";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { httpStatus } from "@/lib/errors";
import { formatLongDate, formatPrice } from "@/lib/format";
import { canShowRenew, describeGivingError, hasAccessUntilEnd, isSubscriptionLate, pendingCharge, planPath } from "@/lib/giving";

function Renew({ subscription }: { subscription: ServiceSubscription }) {
  const { t } = useTranslation();
  const renew = useRenewSubscription(subscription.id);
  const submit = (_currency: Currency, payment: PaymentInput) => renew.mutate({ payment });
  return (
    <section aria-labelledby="renew-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="renew-title" className="font-display text-lg font-bold">{t("subscriptions.detail.renewTitle")}</h2>
      <PaymentForm
        prices={[{ currency: subscription.currency, amount: subscription.price }]}
        purchasableCurrencies={[subscription.currency]}
        isPending={renew.isPending}
        error={renew.error}
        describeError={(error) => describeGivingError(error, subscription.currency)}
        onSubmit={submit}
      />
    </section>
  );
}

function Detail({ id }: { id: string }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { query, timedOut, resume } = useSubscriptionTracking(id);
  const cancel = useCancelSubscription(id);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const subscription = query.data;

  if (query.isLoading) return <Skeleton className="h-64 rounded-2xl" />;
  if (query.isError && httpStatus(query.error) === 404) {
    return (
      <AccessDenied
        title={t("subscriptions.detail.notFoundTitle")}
        description={t("subscriptions.detail.notFound")}
        action={<Button asChild variant="outline"><Link to="/subscriptions/mine">{t("subscriptions.detail.back")}</Link></Button>}
      />
    );
  }
  if (query.isError && !subscription) return <ErrorState onRetry={resume} isRetrying={query.isFetching} />;
  if (!subscription) return null;

  const waiting = pendingCharge(subscription);
  const showRenew = canShowRenew(subscription);
  const end = subscription.current_period_end;
  const reasonKey = `subscriptions.reason.${subscription.status_reason}`;
  const knownReason = ["payment_closed", "no_payment", "cancelled_by_subscriber", "period_elapsed", "grace_elapsed", "refunded"].includes(subscription.status_reason);

  return (
    <div className="mx-auto max-w-xl space-y-4">
      <Button asChild variant="ghost" size="sm" className="-ml-2">
        <Link to="/subscriptions/mine">
          <ArrowLeft aria-hidden /> {t("subscriptions.detail.back")}
        </Link>
      </Button>
      <PageHeader eyebrow={t("subscriptions.detail.eyebrow")} title={subscription.plan.name} className="mb-2" />

      <section className="rounded-2xl border bg-card p-5 shadow-soft">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <SubscriptionStatusBadge status={subscription.status} />
        </div>
        <dl className="space-y-2 text-sm">
          <div className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{t("subscriptions.detail.plan")}</dt>
            <dd className="text-right font-medium">{subscription.plan.owner.display_name}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{t("subscriptions.detail.price")}</dt>
            <dd className="text-right font-display font-bold tabular-nums">{t(`giving.perPeriod.${subscription.period}`, { price: formatPrice(subscription.price, subscription.currency) })}</dd>
          </div>
          {subscription.current_period_start && end && (
            <div className="flex justify-between gap-4">
              <dt className="text-muted-foreground">{t("subscriptions.detail.currentPeriod")}</dt>
              <dd className="text-right font-medium">{t("subscriptions.detail.periodRange", { start: formatLongDate(subscription.current_period_start), end: formatLongDate(end) })}</dd>
            </div>
          )}
          {end && subscription.status !== "CANCELLED" && (
            <div className="flex justify-between gap-4">
              <dt className="text-muted-foreground">{t("subscriptions.detail.nextDue")}</dt>
              <dd className="text-right font-medium">{formatLongDate(end)}</dd>
            </div>
          )}
        </dl>
        <p className="mt-3 text-xs text-muted-foreground">{t("subscriptions.detail.reminderNote")}</p>
      </section>

      {subscription.status === "PENDING_PAYMENT" && (
        <Alert>
          <AlertDescription className="space-y-1">
            <p className="font-semibold">{t("subscriptions.detail.pendingTitle")}</p>
            <p>{t("subscriptions.detail.pendingText")}</p>
          </AlertDescription>
        </Alert>
      )}
      {subscription.status === "ACTIVE" && (
        <div role="status" aria-live="polite" className="rounded-2xl bg-success/10 p-4 text-sm font-semibold text-success">
          {t("subscriptions.detail.activeTitle")}
        </div>
      )}
      {isSubscriptionLate(subscription.status) && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{t("subscriptions.detail.pastDue")}</AlertDescription>
        </Alert>
      )}
      {hasAccessUntilEnd(subscription) && end && (
        <Alert role="status">
          <AlertDescription>{t("subscriptions.detail.cancelledAccess", { date: formatLongDate(end) })}</AlertDescription>
        </Alert>
      )}
      {(subscription.status === "EXPIRED" || subscription.status === "CANCELLED") && knownReason && (
        <p className="text-sm text-muted-foreground">{t(reasonKey)}</p>
      )}

      {waiting?.payment && <PaymentPanel payment={waiting.payment} />}
      {waiting && <p className="text-sm text-muted-foreground">{t("subscriptions.detail.renewPending")}</p>}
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

      {showRenew && <Renew subscription={subscription} />}
      {!showRenew && subscription.status === "ACTIVE" && !waiting && subscription.renewal_open_from && (
        <p className="text-sm text-muted-foreground">{t("subscriptions.detail.renewalOpen", { date: formatLongDate(subscription.renewal_open_from) })}</p>
      )}

      {subscription.charges.length > 0 && (
        <section aria-labelledby="charges-title" className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="charges-title" className="font-display text-lg font-bold">{t("subscriptions.detail.charges")}</h2>
          <ul className="space-y-4">
            {subscription.charges.map((charge) => (
              <li key={charge.id} className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span className="flex items-center gap-2">
                    <span className="font-semibold">{t("subscriptions.detail.chargeLine", { sequence: charge.sequence })}</span>
                    <ChargeStatusBadge status={charge.status} />
                  </span>
                  <span className="font-display font-bold tabular-nums">{formatPrice(charge.amount, charge.currency)}</span>
                </div>
                {charge.paid_at && <p className="text-xs text-muted-foreground">{t("subscriptions.detail.paidOn", { date: formatLongDate(charge.paid_at) })}</p>}
                {charge.status === "PAID" && charge.payment && <Receipt payment={charge.payment} />}
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="flex flex-col gap-2 sm:flex-row">
        {subscription.can_cancel && (
          <Button type="button" variant="outline" className="min-h-11 text-destructive" onClick={() => setConfirmCancel(true)}>
            {t("subscriptions.detail.cancel")}
          </Button>
        )}
        <Button asChild variant="outline" className="min-h-11">
          <Link to={planPath(subscription.plan.id)}>{t("subscriptions.detail.viewPlan")}</Link>
        </Button>
      </div>

      <AlertDialog open={confirmCancel} onOpenChange={setConfirmCancel}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("subscriptions.detail.cancelTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("subscriptions.detail.cancelText")}</AlertDialogDescription>
          </AlertDialogHeader>
          {cancel.isError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{describeGivingError(cancel.error)}</AlertDescription>
            </Alert>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={cancel.isPending}>{t("subscriptions.detail.keep")}</AlertDialogCancel>
            <AlertDialogAction
              disabled={cancel.isPending || !online}
              onClick={(e) => {
                e.preventDefault();
                cancel.mutate(undefined, { onSuccess: () => setConfirmCancel(false) });
              }}
            >
              {cancel.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("subscriptions.detail.cancelConfirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** Détail d'un abonnement (lien des notifications de rappel : `/subscriptions/<id>`). */
const SubscriptionDetail = () => {
  const { id = "" } = useParams();
  return (
    <AccountShell>
      <Detail key={id} id={id} />
    </AccountShell>
  );
};

export default SubscriptionDetail;

import type { ReactNode } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { RefreshCw } from "lucide-react";
import type { Payment } from "@/api/types";
import { ErrorState, PageHeader, StatusBadge } from "@/components/common";
import { PaymentPanel, PromotionStatusBadge, Receipt } from "@/components/billing/Status";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { usePromotionTracking, usePurchaseTracking } from "@/hooks/use-billing";
import { paymentView } from "@/lib/billing";
import { formatLongDate } from "@/lib/format";

type Tracking = ReturnType<typeof usePurchaseTracking> | ReturnType<typeof usePromotionTracking>;

/** Cadre commun : chargement, erreur, arrêt du suivi automatique, paiement et reçu. */
function TrackingFrame({ tracking, title, payment, retryPath, children }: {
  tracking: Tracking;
  title: string;
  payment: Payment | null | undefined;
  retryPath: string | null;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const alreadyOpen = (location.state as { alreadyOpen?: boolean } | null)?.alreadyOpen === true;
  const { query, timedOut, resume } = tracking;

  if (query.isLoading) return <Skeleton className="h-64 rounded-2xl" />;
  if (query.isError && !query.data) return <ErrorState onRetry={resume} isRetrying={query.isFetching} />;

  const view = payment ? paymentView(payment) : null;
  const ended = view === "failed" || view === "expired" || view === "cancelled";

  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageHeader eyebrow={t("pay.track.eyebrow")} title={title} className="mb-2" />
      {alreadyOpen && (
        <Alert>
          <AlertDescription>{t("pay.track.alreadyOpen")}</AlertDescription>
        </Alert>
      )}
      {payment && <PaymentPanel payment={payment} />}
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
      {children}
      {payment && <Receipt payment={payment} />}
      <div className="flex flex-col gap-2 sm:flex-row">
        {ended && retryPath && (
          <Button asChild className="min-h-11">
            <Link to={retryPath}>{t("pay.track.restart")}</Link>
          </Button>
        )}
        <Button asChild variant="outline" className="min-h-11">
          <Link to="/billing">{t("pay.track.seeAll")}</Link>
        </Button>
      </div>
    </div>
  );
}

function PurchaseTracking({ id }: { id: string }) {
  const { t } = useTranslation();
  const tracking = usePurchaseTracking(id);
  const purchase = tracking.query.data;
  const entitlement = purchase?.entitlement;
  return (
    <TrackingFrame
      tracking={tracking}
      title={purchase ? purchase.product.name : t("pay.track.purchaseTitle")}
      payment={purchase?.payment}
      retryPath={purchase ? `/plans/${encodeURIComponent(purchase.product.code)}` : null}
    >
      {entitlement && (
        <section className="rounded-2xl border bg-card p-5 shadow-soft">
          <h2 className="text-sm font-semibold text-muted-foreground">{t("pay.track.planState")}</h2>
          <p className="mt-1 font-bold">{t(`pay.entitlement.${entitlement.status}`)}</p>
          {entitlement.status === "ACTIVE" && entitlement.expires_at && (
            <p className="text-sm text-muted-foreground">{t("pay.until", { date: formatLongDate(entitlement.expires_at) })}</p>
          )}
        </section>
      )}
    </TrackingFrame>
  );
}

function PromotionTracking({ id }: { id: string }) {
  const { t } = useTranslation();
  const tracking = usePromotionTracking(id);
  const promotion = tracking.query.data;
  return (
    <TrackingFrame
      tracking={tracking}
      title={promotion ? promotion.package.name : t("pay.track.promotionTitle")}
      payment={promotion?.payment}
      retryPath={promotion ? `/promote/${promotion.target.type.toLowerCase()}/${promotion.target.id}` : null}
    >
      {promotion && (
        <section className="rounded-2xl border bg-card p-5 shadow-soft">
          <h2 className="text-sm font-semibold text-muted-foreground">{t("pay.track.promotionState")}</h2>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <PromotionStatusBadge status={promotion.status} />
            <StatusBadge kind="sponsored" />
          </div>
          {promotion.status === "ACTIVE" && promotion.ends_at && (
            <p className="mt-2 text-sm text-muted-foreground">{t("pay.until", { date: formatLongDate(promotion.ends_at) })}</p>
          )}
          {(promotion.status_reason === "target_ended" || promotion.status_reason === "target_unavailable") && (
            <p className="mt-2 text-sm text-muted-foreground">{t(`pay.promotion.reason.${promotion.status_reason}`)}</p>
          )}
          {promotion.funding === "CREDIT" && <p className="mt-2 text-sm text-muted-foreground">{t("quota.credit.funded")}</p>}
          {promotion.status === "PENDING_PAYMENT" && <p className="mt-2 text-sm text-muted-foreground">{t("pay.promotion.notShownYet")}</p>}
        </section>
      )}
    </TrackingFrame>
  );
}

const PaymentTracking = ({ kind }: { kind: "purchase" | "promotion" }) => {
  const { id = "" } = useParams();
  return (
    <AccountShell>
      {kind === "purchase" ? <PurchaseTracking key={id} id={id} /> : <PromotionTracking key={id} id={id} />}
    </AccountShell>
  );
};

export default PaymentTracking;

import { useEffect } from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, RefreshCw } from "lucide-react";
import { ErrorState, PageHeader } from "@/components/common";
import { PaymentPanel, Receipt } from "@/components/billing/Status";
import { PdfDownloadButton } from "@/components/events/PdfDownloadButton";
import { TicketCard } from "@/components/events/TicketCard";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { eventKeys, useOrderTracking } from "@/hooks/use-events";
import { eventPath, showsQr } from "@/lib/events";
import { formatClockTime, formatPrice } from "@/lib/format";

function OrderTracking({ id }: { id: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { query, timedOut, resume } = useOrderTracking(id);
  const order = query.data;

  // Le jeton des billets ne reste pas en mémoire une fois l'écran quitté
  useEffect(() => () => queryClient.removeQueries({ queryKey: eventKeys.order(id) }), [queryClient, id]);

  if (query.isLoading) return <Skeleton className="h-64 rounded-2xl" />;
  if (query.isError && !order) return <ErrorState onRetry={resume} isRetrying={query.isFetching} />;
  if (!order) return null;

  const reason = order.status_reason || (order.status === "EXPIRED" ? "reservation_elapsed" : "payment_closed");

  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageHeader eyebrow={t("events.order.eyebrow")} title={order.event.title} className="mb-2" />

      <section className="rounded-2xl border bg-card p-5 shadow-soft">
        <dl className="space-y-2 text-sm">
          <div className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{t("events.order.tickets")}</dt>
            <dd className="text-right font-medium">{t("events.order.line", { count: order.quantity, name: order.ticket_type.name })}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{t("events.order.total")}</dt>
            <dd className="text-right font-display font-bold tabular-nums">
              {Number(order.total_amount) === 0 ? t("events.free") : formatPrice(order.total_amount, order.currency)}
            </dd>
          </div>
        </dl>
        <p className="mt-3 text-xs text-muted-foreground">{t("events.order.noFees")}</p>
      </section>

      {order.status === "PENDING_PAYMENT" && (
        <>
          {order.payment ? (
            <PaymentPanel payment={order.payment} />
          ) : (
            <div role="status" aria-live="polite" className="rounded-2xl bg-muted p-5">
              <p className="font-bold">{t("events.order.pendingTitle")}</p>
            </div>
          )}
          <Alert>
            <AlertDescription className="space-y-1">
              <p>{t("events.order.pendingNote")}</p>
              {order.reserved_until && <p>{t("events.order.reservedUntil", { time: formatClockTime(order.reserved_until) })}</p>}
            </AlertDescription>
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

      {order.status === "CONFIRMED" && (
        <>
          <div role="status" aria-live="polite" className="flex items-start gap-3 rounded-2xl bg-success/10 p-5 text-success">
            <CheckCircle2 className="mt-0.5 h-6 w-6 shrink-0" aria-hidden />
            <div>
              <p className="font-bold">{t("events.order.confirmedTitle")}</p>
              <p className="text-sm text-foreground">{t("events.order.confirmedText", { count: order.tickets.length })}</p>
            </div>
          </div>
          {order.tickets.some(showsQr) && (
            <PdfDownloadButton url={`events/orders/${order.id}/pdf/`} filename={`billets-${order.id.slice(0, 8)}.pdf`} label={t("events.order.downloadPdf", { count: order.tickets.filter(showsQr).length })} />
          )}
          <div className="space-y-4">
            {order.tickets.map((ticket) => (
              <TicketCard key={ticket.id} ticket={ticket} />
            ))}
          </div>
        </>
      )}

      {(order.status === "CANCELLED" || order.status === "EXPIRED") && (
        <>
          {order.payment && <PaymentPanel payment={order.payment} />}
          <Alert variant="destructive" role="alert">
            <AlertDescription className="space-y-1">
              <p className="font-semibold">{t(`events.order.endedTitle.${order.status}`)}</p>
              <p>{t(`events.order.reason.${reason}`)}</p>
              {order.refund_requested && <p>{t("events.order.refundRequested")}</p>}
            </AlertDescription>
          </Alert>
        </>
      )}

      {order.payment && <Receipt payment={order.payment} />}

      <div className="flex flex-col gap-2 sm:flex-row">
        {order.status === "CONFIRMED" && (
          <Button asChild className="min-h-11">
            <Link to="/events/tickets">{t("events.myTickets")}</Link>
          </Button>
        )}
        <Button asChild variant="outline" className="min-h-11">
          <Link to={eventPath(order.event.id)}>{t("events.order.backToEvent")}</Link>
        </Button>
      </div>
    </div>
  );
}

const EventOrder = () => {
  const { id = "" } = useParams();
  return (
    <AccountShell>
      <OrderTracking key={id} id={id} />
    </AccountShell>
  );
};

export default EventOrder;

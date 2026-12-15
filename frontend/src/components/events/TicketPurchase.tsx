import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2, Minus, Plus } from "lucide-react";
import type { EventDetail, EventTicketType, Currency, PaymentInput } from "@/api/types";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { ResponsiveDialog } from "@/components/common/ResponsiveDialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/AuthContext";
import { useCreateOrder } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { loginPath, registerPath } from "@/lib/auth-paths";
import {
  clampQuantity,
  describeEventError,
  displayTotal,
  isBuyable,
  isEventOnSale,
  maxQuantity,
  readTicketSelection,
  ticketSelectionPath,
} from "@/lib/events";
import { formatPrice } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Types de billets, quantité, puis paiement Mobile Money (ou émission directe d'un billet gratuit). */
export function TicketPurchase({ event }: { event: EventDetail }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { isAuthenticated } = useAuth();
  const online = useOnlineStatus();
  const order = useCreateOrder(event.id);
  const buyable = event.ticket_types.filter(isBuyable);
  // Retour d'inscription ou de connexion : le choix fait avant est repris depuis l'URL (validé et borné)
  const [searchParams] = useSearchParams();
  const [restored] = useState(() => readTicketSelection(searchParams, event.ticket_types));
  const [typeId, setTypeId] = useState(restored.typeId);
  const [quantity, setQuantity] = useState(restored.quantity);
  const [askAccount, setAskAccount] = useState(false);
  const selected: EventTicketType | undefined = buyable.find((type) => type.id === typeId) ?? buyable[0];

  // La fiche est relue (places restantes) : une sélection devenue invalide revient au premier type disponible
  useEffect(() => {
    if (selected && quantity > maxQuantity(selected)) setQuantity(clampQuantity(quantity, selected));
  }, [selected, quantity]);

  if (event.ticket_types.length === 0) {
    return (
      <section aria-labelledby="tickets-title" className="rounded-2xl border bg-card p-5 shadow-soft">
        <h2 id="tickets-title" className="font-display text-lg font-bold">{t("events.tickets.title")}</h2>
        <p className="mt-2 text-sm text-muted-foreground">{t("events.tickets.freeEntry")}</p>
      </section>
    );
  }

  const closed = !isEventOnSale(event.status);
  const go = (created: { id: string }) => navigate(`/events/orders/${created.id}`);

  const submitFree = () => {
    if (!selected || order.isPending || !online) return;
    order.mutate({ ticket_type_id: selected.id, quantity }, { onSuccess: go });
  };
  const submitPaid = (_currency: Currency, payment: PaymentInput) => {
    if (!selected) return;
    order.mutate({ ticket_type_id: selected.id, quantity, payment }, { onSuccess: go });
  };

  return (
    <section id="billets" aria-labelledby="tickets-title" className="scroll-mt-24 space-y-5 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="tickets-title" className="font-display text-lg font-bold">{t("events.tickets.title")}</h2>

      <ul className="space-y-2">
        {event.ticket_types.map((type) => {
          const available = isBuyable(type);
          const checked = selected?.id === type.id;
          return (
            <li key={type.id}>
              <label
                className={cn(
                  "flex min-h-14 items-center gap-3 rounded-xl border px-3 py-2.5 text-sm",
                  available ? "cursor-pointer" : "cursor-not-allowed opacity-70",
                  checked && "border-primary bg-primary/5",
                )}
              >
                <input
                  type="radio"
                  name="ticket-type"
                  value={type.id}
                  checked={checked}
                  disabled={!available || closed || order.isPending}
                  onChange={() => {
                    setTypeId(type.id);
                    setQuantity(1);
                  }}
                  className="h-4 w-4 shrink-0 accent-primary"
                />
                <span className="min-w-0 flex-1">
                  <span className="block font-semibold">{type.name}</span>
                  {type.description && <span className="block text-xs text-muted-foreground">{type.description}</span>}
                  <span className="block text-xs text-muted-foreground">
                    {type.sold_out
                      ? t("events.tickets.soldOut")
                      : !type.on_sale
                        ? t("events.tickets.notOnSale")
                        : t("events.tickets.remaining", { count: type.remaining })}
                  </span>
                </span>
                <span className="font-display font-bold tabular-nums">{type.is_free ? t("events.free") : formatPrice(type.price, type.currency)}</span>
              </label>
            </li>
          );
        })}
      </ul>

      {closed ? (
        <Alert>
          <AlertDescription>{t("events.errors.event_not_on_sale")}</AlertDescription>
        </Alert>
      ) : !event.ticketing_available ? (
        <Alert>
          <AlertDescription>{t("events.tickets.unavailable")}</AlertDescription>
        </Alert>
      ) : !selected ? (
        <Alert>
          <AlertDescription>{t("events.tickets.allSoldOut")}</AlertDescription>
        </Alert>
      ) : (
        <div className="space-y-5">
          <div className="space-y-1.5">
            <span id="ticket-quantity-label" className="text-sm font-medium">
              {t("events.tickets.quantity")}
            </span>
            <div role="group" aria-labelledby="ticket-quantity-label" aria-describedby="ticket-quantity-help" className="flex items-center gap-3">
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-12 w-12"
                aria-label={t("events.tickets.remove")}
                disabled={order.isPending || quantity <= 1}
                onClick={() => setQuantity(clampQuantity(quantity - 1, selected))}
              >
                <Minus aria-hidden />
              </Button>
              <output id="ticket-quantity" aria-live="polite" className="min-w-10 text-center font-display text-xl font-bold tabular-nums">
                {quantity}
              </output>
              <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-12 w-12"
                aria-label={t("events.tickets.add")}
                disabled={order.isPending || quantity >= maxQuantity(selected)}
                onClick={() => setQuantity(clampQuantity(quantity + 1, selected))}
              >
                <Plus aria-hidden />
              </Button>
            </div>
            <p id="ticket-quantity-help" className="text-xs text-muted-foreground">
              {t("events.tickets.quantityHelp", { max: maxQuantity(selected) })}
              {selected.is_free && <> {t("events.tickets.freeLimit", { max: selected.max_per_order })}</>}
            </p>
          </div>

          {!isAuthenticated ? (
            <div className="space-y-3">
              <p className="flex items-baseline justify-between gap-3 rounded-xl bg-muted/60 p-4">
                <span className="text-sm font-medium">{t("pay.form.total")}</span>
                <span className="font-display text-xl font-extrabold tabular-nums">
                  {selected.is_free ? t("events.free") : formatPrice(displayTotal(selected, quantity), selected.currency)}
                </span>
              </p>
              <Button type="button" className="min-h-12 w-full" onClick={() => setAskAccount(true)}>
                {selected.is_free ? t("events.tickets.getFree") : t("events.tickets.buy")}
              </Button>
              <p className="text-xs text-muted-foreground">{t("events.tickets.accountRequired")}</p>
              <ResponsiveDialog
                open={askAccount}
                onOpenChange={setAskAccount}
                title={t("events.tickets.account.title")}
                description={t("events.tickets.account.description", { count: quantity, name: selected.name })}
              >
                <div className="grid gap-2">
                  <Button asChild className="min-h-12">
                    <Link to={registerPath(ticketSelectionPath(event.id, selected.id, quantity))}>{t("events.tickets.account.register")}</Link>
                  </Button>
                  <Button asChild variant="outline" className="min-h-12">
                    <Link to={loginPath(ticketSelectionPath(event.id, selected.id, quantity))}>{t("events.tickets.account.login")}</Link>
                  </Button>
                </div>
              </ResponsiveDialog>
            </div>
          ) : selected.is_free ? (
            <div className="space-y-3">
              {order.isError && (
                <Alert variant="destructive" role="alert">
                  <AlertDescription>{describeEventError(order.error)}</AlertDescription>
                </Alert>
              )}
              {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}
              <Button type="button" className="min-h-12 w-full" disabled={order.isPending || !online} onClick={submitFree}>
                {order.isPending && <Loader2 className="animate-spin" aria-hidden />}
                {t("events.tickets.getFree")}
              </Button>
            </div>
          ) : (
            <PaymentForm
              prices={[{ currency: selected.currency, amount: displayTotal(selected, quantity) }]}
              purchasableCurrencies={[selected.currency]}
              isPending={order.isPending}
              error={order.error}
              describeError={describeEventError}
              onSubmit={submitPaid}
            />
          )}
        </div>
      )}
    </section>
  );
}

import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import type { EventDetail, EventTicketType, Currency, PaymentInput } from "@/api/types";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/contexts/AuthContext";
import { useCreateOrder } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { loginPath } from "@/lib/auth-paths";
import { clampQuantity, describeEventError, displayTotal, isBuyable, isEventOnSale, maxQuantity } from "@/lib/events";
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
  const [typeId, setTypeId] = useState("");
  const [quantity, setQuantity] = useState(1);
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
    <section aria-labelledby="tickets-title" className="space-y-5 rounded-2xl border bg-card p-5 shadow-soft">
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
      ) : !isAuthenticated ? (
        <Button asChild className="min-h-12 w-full">
          <Link to={loginPath(`/events/${event.id}`)}>{t("events.tickets.loginToBuy")}</Link>
        </Button>
      ) : (
        <div className="space-y-5">
          <div className="space-y-1.5">
            <Label htmlFor="ticket-quantity">{t("events.tickets.quantity")}</Label>
            <Input
              id="ticket-quantity"
              type="number"
              inputMode="numeric"
              min={1}
              max={maxQuantity(selected)}
              value={quantity}
              disabled={order.isPending}
              aria-describedby="ticket-quantity-help"
              className="h-12 w-28"
              onChange={(e) => setQuantity(clampQuantity(Number(e.target.value), selected))}
            />
            <p id="ticket-quantity-help" className="text-xs text-muted-foreground">
              {t("events.tickets.quantityHelp", { max: maxQuantity(selected) })}
            </p>
          </div>

          {selected.is_free ? (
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

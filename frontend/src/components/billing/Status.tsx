import { useTranslation } from "react-i18next";
import { Ban, CheckCircle2, Clock, Loader2, SearchCheck, TimerOff, XCircle, type LucideIcon } from "lucide-react";
import type { Payment, PromotionStatus } from "@/api/types";
import { Badge, badgeVariants } from "@/components/ui/badge";
import { paymentView, type PaymentView } from "@/lib/billing";
import { formatDateTime, formatPrice } from "@/lib/format";
import { cn } from "@/lib/utils";

const VIEW_STYLE: Record<PaymentView, { icon: LucideIcon; tone: string }> = {
  pending: { icon: Loader2, tone: "bg-muted text-foreground" },
  checking: { icon: SearchCheck, tone: "bg-sun/20 text-foreground" },
  paid: { icon: CheckCircle2, tone: "bg-success/10 text-success" },
  failed: { icon: XCircle, tone: "bg-destructive/10 text-destructive" },
  expired: { icon: TimerOff, tone: "bg-muted text-foreground" },
  cancelled: { icon: Ban, tone: "bg-muted text-foreground" },
};

/** Statut du PAIEMENT, tel que renvoyé par le serveur. Indépendant du statut de la promotion ou du plan (règle 8). */
export function PaymentStatusBadge({ payment }: { payment: Payment }) {
  const { t } = useTranslation();
  const view = paymentView(payment);
  return (
    <Badge variant="outline" className={cn("border-transparent", VIEW_STYLE[view].tone)}>
      {t(`pay.payment.badge.${view}`)}
    </Badge>
  );
}

export function PromotionStatusBadge({ status }: { status: PromotionStatus }) {
  const { t } = useTranslation();
  const tone = status === "ACTIVE" ? "bg-success/10 text-success" : status === "SUSPENDED" ? "bg-destructive/10 text-destructive" : "bg-muted text-foreground";
  return (
    <span className={cn(badgeVariants({ variant: "outline" }), "border-transparent", tone)}>{t(`pay.promotion.status.${status}`)}</span>
  );
}

/** État du paiement avec son explication, annoncé aux lecteurs d'écran à chaque changement. */
export function PaymentPanel({ payment }: { payment: Payment }) {
  const { t } = useTranslation();
  const view = paymentView(payment);
  const { icon: Icon, tone } = VIEW_STYLE[view];
  return (
    <div role="status" aria-live="polite" className={cn("flex items-start gap-3 rounded-2xl p-5", tone)}>
      {view === "pending" ? <Clock className="mt-0.5 h-6 w-6 shrink-0" aria-hidden /> : <Icon className="mt-0.5 h-6 w-6 shrink-0" aria-hidden />}
      <div className="min-w-0">
        <p className="font-bold">{t(`pay.payment.title.${view}`)}</p>
        <p className="text-sm text-foreground">{t(`pay.payment.body.${view}`)}</p>
        <p className="mt-2 text-sm font-semibold tabular-nums text-foreground">
          {formatPrice(payment.total_amount, payment.currency)} · {payment.reference}
        </p>
      </div>
    </div>
  );
}

/** « Reçu de paiement » (jamais « facture »), présent seulement quand le serveur le fournit. */
export function Receipt({ payment }: { payment: Payment }) {
  const { t } = useTranslation();
  const receipt = payment.receipt;
  if (!payment.is_paid || !receipt) return null;
  const rows: [string, string][] = [
    [t("pay.receipt.number"), receipt.number],
    ...(receipt.paid_at ? [[t("pay.receipt.paidAt"), formatDateTime(receipt.paid_at)] as [string, string]] : []),
    [t("pay.receipt.amount"), formatPrice(receipt.item_amount, receipt.currency)],
    [t("pay.receipt.providerFee"), formatPrice(receipt.provider_fee, receipt.currency)],
    [t("pay.receipt.total"), formatPrice(receipt.total_amount, receipt.currency)],
    [t("pay.receipt.method"), t(`pay.method.${receipt.method}`)],
    ...(receipt.msisdn_masked ? [[t("pay.receipt.phone"), receipt.msisdn_masked] as [string, string]] : []),
  ];
  return (
    <section aria-labelledby="receipt-title" className="rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="receipt-title" className="font-display text-lg font-bold">
        {t("pay.receipt.title")}
      </h2>
      <dl className="mt-3 space-y-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="text-right font-medium tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

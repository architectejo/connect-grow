import { useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import type { CatalogPrice, Currency, PaymentInput, PaymentMethod } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { PAYMENT_METHODS, describeBillingError, normalizeMsisdn } from "@/lib/billing";
import { apiErrorCode } from "@/lib/errors";
import { formatPrice } from "@/lib/format";
import { Choices } from "./Choices";

interface PaymentFormProps {
  /** Prix lus dans le catalogue du serveur ; affichés, jamais envoyés. */
  prices: CatalogPrice[];
  purchasableCurrencies: Currency[];
  isPending: boolean;
  error: unknown;
  onSubmit: (currency: Currency, payment: PaymentInput) => void;
  /** Texte d'un refus propre à l'écran (ex. billetterie) ; par défaut, celui des achats de plans et promotions. */
  describeError?: (error: unknown) => string;
  /** Champs propres à l'écran (montant libre d'un don, anonymat…), affichés en tête du formulaire. */
  children?: ReactNode;
}

/** Devise, opérateur et numéro Mobile Money. Le numéro reste dans l'état local de ce formulaire, nulle part ailleurs. */
export function PaymentForm({ prices, purchasableCurrencies, isPending, error, onSubmit, describeError = describeBillingError, children }: PaymentFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const available = prices.filter((price) => purchasableCurrencies.includes(price.currency));
  const [currency, setCurrency] = useState<Currency | "">("");
  const [method, setMethod] = useState<PaymentMethod>("MPESA");
  const [phone, setPhone] = useState("");
  const [invalid, setInvalid] = useState(false);
  // USD proposé d'abord quand il existe ; sinon la première devise vendue
  const selected = available.find((p) => p.currency === currency) ?? available.find((p) => p.currency === "USD") ?? available[0];

  if (!selected) {
    return (
      <Alert>
        <AlertDescription>{t("pay.errors.product_not_purchasable")}</AlertDescription>
      </Alert>
    );
  }

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const msisdn = normalizeMsisdn(phone);
    setInvalid(!msisdn);
    if (!msisdn || isPending || !online) return;
    onSubmit(selected.currency, { method, msisdn });
  };

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      {children}
      {available.length > 1 && (
        <Choices
          legend={t("pay.form.currency")}
          value={selected.currency}
          onChange={(value) => setCurrency(value as Currency)}
          disabled={isPending}
          options={available.map((price) => ({ value: price.currency, label: formatPrice(price.amount, price.currency), hint: price.currency }))}
        />
      )}

      <Choices
        legend={t("pay.form.method")}
        value={method}
        onChange={(value) => setMethod(value as PaymentMethod)}
        disabled={isPending}
        options={PAYMENT_METHODS.map((value) => ({ value, label: t(`pay.method.${value}`) }))}
      />

      <div className="space-y-1.5">
        <Label htmlFor="msisdn">{t("pay.form.phone")}</Label>
        <Input
          id="msisdn"
          type="tel"
          inputMode="tel"
          autoComplete="off"
          value={phone}
          disabled={isPending}
          placeholder={t("pay.form.phonePlaceholder")}
          aria-invalid={invalid || undefined}
          aria-describedby="msisdn-help"
          onChange={(e) => {
            setPhone(e.target.value);
            setInvalid(false);
          }}
        />
        <p id="msisdn-help" className={invalid ? "text-sm font-medium text-destructive" : "text-xs text-muted-foreground"}>
          {invalid ? t("pay.form.phoneInvalid") : t("pay.form.phoneHelp")}
        </p>
      </div>

      <p className="flex items-baseline justify-between gap-3 rounded-xl bg-muted/60 p-4">
        <span className="text-sm font-medium">{t("pay.form.total")}</span>
        <span className="font-display text-xl font-extrabold tabular-nums">{formatPrice(selected.amount, selected.currency)}</span>
      </p>

      {!!error && (
        <Alert variant="destructive" role="alert">
          <AlertDescription className="space-y-1">
            <p>{describeError(error)}</p>
            {apiErrorCode(error) === "idempotency_conflict" && (
              <Link to="/billing" className="font-semibold underline">
                {t("pay.track.seeAll")}
              </Link>
            )}
          </AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <Button type="submit" className="min-h-12 w-full" disabled={isPending || !online}>
        {isPending && <Loader2 className="animate-spin" aria-hidden />}
        {isPending ? t("pay.form.sending") : t("pay.form.submit")}
      </Button>
      <p className="text-xs text-muted-foreground">{t("pay.form.confirmNote")}</p>
    </form>
  );
}

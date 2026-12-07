import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { CampaignDetail, Currency, PaymentInput } from "@/api/types";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/contexts/AuthContext";
import { useCreateDonation } from "@/hooks/use-campaigns";
import { loginPath } from "@/lib/auth-paths";
import { formatPrice } from "@/lib/format";
import { MAX_DONATION_MESSAGE, campaignPath, checkDonationAmount, describeGivingError, donationMessageTooLong, donationPath } from "@/lib/giving";
import { cn } from "@/lib/utils";

/**
 * Don : montant libre (bornes du serveur), devise de la campagne, anonymat, message, puis Mobile Money.
 * L'écran ne dit jamais « merci » : il mène au suivi du don, qui attend la confirmation du serveur.
 */
export function DonationForm({ campaign }: { campaign: CampaignDetail }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { isAuthenticated } = useAuth();
  const donation = useCreateDonation(campaign.id);
  const [amount, setAmount] = useState("");
  const [anonymous, setAnonymous] = useState(false);
  const [message, setMessage] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const { min_amount: min, max_amount: max, suggested_amounts: suggested } = campaign.donation;
  const currency: Currency = campaign.currency;

  const check = checkDonationAmount(amount, min, max);
  const amountError = submitted && !check.ok ? (check as { reason: "invalid" | "below" | "above" }).reason : null;
  const tooLong = donationMessageTooLong(message);

  if (!campaign.donation.open) {
    return (
      <section aria-labelledby="donate-title" className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
        <h2 id="donate-title" className="font-display text-lg font-bold">{t("campaigns.donate.title")}</h2>
        <Alert>
          <AlertDescription>{t(`campaigns.closedReason.${campaign.donation.closed_reason ?? "campaign_not_active"}`)}</AlertDescription>
        </Alert>
      </section>
    );
  }

  if (!isAuthenticated) {
    return (
      <section aria-labelledby="donate-title" className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
        <h2 id="donate-title" className="font-display text-lg font-bold">{t("campaigns.donate.title")}</h2>
        <Button asChild className="min-h-12 w-full">
          <Link to={loginPath(campaignPath(campaign.id))}>{t("campaigns.loginToDonate")}</Link>
        </Button>
      </section>
    );
  }

  const submit = (_currency: Currency, payment: PaymentInput) => {
    setSubmitted(true);
    if (!check.ok || tooLong) return;
    donation.mutate(
      { amount: check.amount, currency, anonymous, ...(message.trim() ? { message: message.trim() } : {}), payment },
      { onSuccess: (created) => navigate(donationPath(created.id)) },
    );
  };

  return (
    <section aria-labelledby="donate-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="donate-title" className="font-display text-lg font-bold">{t("campaigns.donate.title")}</h2>
      <PaymentForm
        prices={[{ currency, amount: check.ok ? check.amount : "" }]}
        purchasableCurrencies={[currency]}
        isPending={donation.isPending}
        error={donation.error}
        describeError={(error) => describeGivingError(error, currency)}
        onSubmit={submit}
      >
        <div className="space-y-3">
          {suggested.length > 0 && (
            <div role="group" aria-label={t("campaigns.donate.suggested")} className="flex flex-wrap gap-2">
              {suggested.map((value) => (
                <button
                  key={value}
                  type="button"
                  disabled={donation.isPending}
                  aria-pressed={check.ok && Number(check.amount) === Number(value)}
                  aria-label={t("campaigns.donate.suggestedAmount", { amount: formatPrice(value, currency) })}
                  onClick={() => setAmount(value)}
                  className={cn(
                    "min-h-11 rounded-full border px-4 py-2 text-sm font-semibold tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    check.ok && Number(check.amount) === Number(value) ? "border-primary bg-primary text-primary-foreground" : "bg-card",
                  )}
                >
                  {formatPrice(value, currency)}
                </button>
              ))}
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="donation-amount">{t("campaigns.donate.amount", { currency })}</Label>
            <Input
              id="donation-amount"
              inputMode="decimal"
              autoComplete="off"
              value={amount}
              disabled={donation.isPending}
              aria-invalid={amountError ? true : undefined}
              aria-describedby="donation-amount-help"
              className="h-12"
              onChange={(e) => setAmount(e.target.value)}
            />
            <p id="donation-amount-help" className={amountError ? "text-sm font-medium text-destructive" : "text-xs text-muted-foreground"}>
              {amountError
                ? t(`campaigns.donate.errors.${amountError}`, { min: formatPrice(min, currency), max: formatPrice(max, currency) })
                : t("campaigns.donate.amountHelp", { min: formatPrice(min, currency), max: formatPrice(max, currency) })}
            </p>
          </div>

          <div className="space-y-1.5">
            <label className="flex min-h-11 cursor-pointer items-start gap-3 text-sm">
              <input type="checkbox" checked={anonymous} disabled={donation.isPending} onChange={(e) => setAnonymous(e.target.checked)} className="mt-1 h-4 w-4 accent-primary" aria-describedby="donation-anon-help" />
              <span className="font-semibold">{t("campaigns.donate.anonymous")}</span>
            </label>
            <p id="donation-anon-help" className="text-xs text-muted-foreground">{t("campaigns.donate.anonymousHelp")}</p>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="donation-message">{t("campaigns.donate.message")}</Label>
            <Textarea id="donation-message" rows={3} value={message} disabled={donation.isPending} aria-invalid={tooLong ? true : undefined} aria-describedby="donation-message-help" onChange={(e) => setMessage(e.target.value)} />
            <p id="donation-message-help" className={tooLong ? "text-sm font-medium text-destructive" : "text-xs text-muted-foreground"}>
              {tooLong ? t("campaigns.donate.messageTooLong") : t("campaigns.donate.messageHelp", { length: message.length, max: MAX_DONATION_MESSAGE })}
            </p>
          </div>
        </div>
      </PaymentForm>
      <p className="text-xs text-muted-foreground">{t("campaigns.donate.noFees")}</p>
    </section>
  );
}

import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import type { ManagedServicePlan } from "@/api/types";
import { Choices } from "@/components/billing/Choices";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { CURRENCIES, SUBSCRIPTION_PERIODS, describeGivingError, planPayload, validatePlanDraft, type PlanDraft } from "@/lib/giving";

interface PlanFormProps {
  plan?: ManagedServicePlan;
  isPending: boolean;
  error: unknown;
  onSubmit: (body: ReturnType<typeof planPayload> & { is_active?: boolean }) => void;
}

/** Création et modification d'une formule. Prix, devise et périodicité sont figés dès qu'un abonnement existe. */
export function PlanForm({ plan, isPending, error, onSubmit }: PlanFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const locked = !!plan?.locked;
  const [draft, setDraft] = useState<PlanDraft>({
    name: plan?.name ?? "",
    description: plan?.description ?? "",
    price: plan?.price ?? "",
    currency: plan?.currency ?? "USD",
    period: plan?.period ?? "MONTHLY",
  });
  const [isActive, setIsActive] = useState(plan?.is_active ?? true);
  const [submitted, setSubmitted] = useState(false);
  const errors = submitted ? validatePlanDraft(draft, locked) : {};
  const set = <K extends keyof PlanDraft>(key: K, value: PlanDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(validatePlanDraft(draft, locked)).length > 0 || isPending || !online) return;
    onSubmit({ ...planPayload(draft, locked), ...(plan ? { is_active: isActive } : {}) });
  };

  const field = (id: string, key: keyof typeof errors, disabled = false) => ({
    id: `plan-${id}`,
    "aria-invalid": errors[key] ? true : undefined,
    "aria-describedby": errors[key] ? `plan-${id}-error` : undefined,
    disabled: isPending || disabled,
  });
  const fieldError = (id: string, key: keyof typeof errors) =>
    errors[key] && (
      <p id={`plan-${id}-error`} className="text-sm font-medium text-destructive">
        {t(`subscriptions.form.errors.${errors[key]}`)}
      </p>
    );

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <div className="space-y-1.5">
        <Label htmlFor="plan-name">{t("subscriptions.form.name")}</Label>
        <Input {...field("name", "name")} value={draft.name} maxLength={80} onChange={(e) => set("name", e.target.value)} className="h-12" />
        {fieldError("name", "name")}
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="plan-description">{t("subscriptions.form.description")}</Label>
        <Textarea {...field("description", "description")} value={draft.description} rows={4} maxLength={1000} onChange={(e) => set("description", e.target.value)} />
        {fieldError("description", "description")}
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="plan-price">{t("subscriptions.form.price")}</Label>
        <Input {...field("price", "price", locked)} inputMode="decimal" value={draft.price} onChange={(e) => set("price", e.target.value)} className="h-12" />
        {fieldError("price", "price")}
      </div>
      <Choices
        legend={t("subscriptions.form.currency")}
        value={draft.currency}
        onChange={(value) => set("currency", value as PlanDraft["currency"])}
        disabled={isPending || locked}
        options={CURRENCIES.map((value) => ({ value, label: t(`giving.currencyOption.${value}`) }))}
      />
      <Choices
        legend={t("subscriptions.form.period")}
        value={draft.period}
        onChange={(value) => set("period", value as PlanDraft["period"])}
        disabled={isPending || locked}
        options={SUBSCRIPTION_PERIODS.map((value) => ({ value, label: t(`giving.period.${value}`) }))}
      />
      {locked && <p className="text-xs text-muted-foreground">{t("subscriptions.manage.locked")}</p>}

      {plan && (
        <div className="space-y-1">
          <label className="flex min-h-11 cursor-pointer items-start gap-3 text-sm">
            <input type="checkbox" checked={isActive} disabled={isPending} onChange={(e) => setIsActive(e.target.checked)} className="mt-1 h-4 w-4 accent-primary" aria-describedby="plan-active-help" />
            <span className="font-semibold">{t("subscriptions.form.isActive")}</span>
          </label>
          <p id="plan-active-help" className="text-xs text-muted-foreground">{t("subscriptions.manage.deactivateNote")}</p>
        </div>
      )}

      {!!error && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeGivingError(error, draft.currency)}</AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <Button type="submit" className="min-h-12 w-full sm:w-auto" disabled={isPending || !online}>
        {isPending && <Loader2 className="animate-spin" aria-hidden />}
        {plan ? t("subscriptions.form.save") : t("subscriptions.form.create")}
      </Button>
    </form>
  );
}

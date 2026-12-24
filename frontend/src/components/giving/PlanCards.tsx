import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { ServicePlan } from "@/api/types";
import { Button } from "@/components/ui/button";
import { formatPrice } from "@/lib/format";
import { planPath } from "@/lib/giving";

/** Formules d'abonnement publiques d'un propriétaire : nom, prix par période, services inclus et accès à la fiche. */
export function PlanCards({ plans }: { plans: ServicePlan[] }) {
  const { t } = useTranslation();
  return (
    <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {plans.map((plan) => (
        <li key={plan.id} className="flex flex-col gap-3 rounded-2xl border bg-card p-5 shadow-soft">
          <h2 className="break-words text-lg font-bold">{plan.name}</h2>
          <p className="font-display text-xl font-extrabold tabular-nums">{t(`giving.perPeriod.${plan.period}`, { price: formatPrice(plan.price, plan.currency) })}</p>
          {plan.description && <p className="whitespace-pre-line break-words text-sm text-muted-foreground">{plan.description}</p>}
          <Button asChild className="mt-auto min-h-11" aria-label={t("subscriptions.chooseNamed", { name: plan.name })}>
            <Link to={planPath(plan.id)}>{t("subscriptions.choose")}</Link>
          </Button>
        </li>
      ))}
    </ul>
  );
}

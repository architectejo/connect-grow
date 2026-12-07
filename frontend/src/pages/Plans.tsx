import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Check, Info, Layers } from "lucide-react";
import type { Plan, PlanCapability } from "@/api/types";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { usePlans } from "@/hooks/use-billing";
import { formatPrice } from "@/lib/format";

function capabilityValue(capability: PlanCapability, t: (key: string) => string): string {
  if (capability.unlimited) return t("pay.plans.unlimited");
  if (capability.level) return t(`pay.plans.level.${capability.level}`);
  return capability.limit === null ? "" : String(capability.limit);
}

function PlanCard({ plan }: { plan: Plan }) {
  const { t } = useTranslation();
  const prices = plan.prices.filter((price) => plan.purchasable_currencies.includes(price.currency));
  return (
    <article className="flex flex-col rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex items-start justify-between gap-2">
        <h2 className="font-display text-xl font-bold">{plan.name}</h2>
        {plan.is_demo && <Badge variant="secondary">{t("pay.demo")}</Badge>}
      </div>
      {plan.description && <p className="mt-1 text-sm text-muted-foreground">{plan.description}</p>}
      <p className="mt-4 font-display text-2xl font-extrabold tabular-nums">
        {prices.map((price) => formatPrice(price.amount, price.currency)).join(" · ")}
      </p>
      <p className="text-xs text-muted-foreground">{t("pay.days", { count: plan.period_days })}</p>
      <ul className="mt-4 flex-1 space-y-2 text-sm">
        {plan.capabilities.map((capability) => (
          <li key={capability.code} className="flex items-start gap-2">
            <Check className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden />
            <span className="flex-1">{capability.label}</span>
            <span className="font-semibold tabular-nums">{capabilityValue(capability, t)}</span>
          </li>
        ))}
      </ul>
      {prices.length > 0 ? (
        <Button asChild className="mt-5 min-h-11">
          <Link to={`/plans/${encodeURIComponent(plan.code)}`} aria-label={t("pay.plans.chooseNamed", { name: plan.name })}>
            {t("pay.plans.choose")}
          </Link>
        </Button>
      ) : (
        <p className="mt-5 text-sm text-muted-foreground">{t("pay.errors.product_not_purchasable")}</p>
      )}
    </article>
  );
}

/** Catalogue public des plans : prix, durées et capacités viennent tous du serveur (règle 11). */
const Plans = () => {
  const { t } = useTranslation();
  const plans = usePlans();

  return (
    <AppShell>
      <PageHeader eyebrow={t("pay.plans.eyebrow")} title={t("pay.plans.title")} description={t("pay.plans.description")} />
      <p className="mb-6 flex items-start gap-2 rounded-xl bg-muted/60 p-4 text-sm text-muted-foreground">
        <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden /> {t("pay.plans.scope")}
      </p>
      {plans.isLoading ? (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3" role="status" aria-label={t("states.loading")}>
          {[0, 1].map((i) => (
            <Skeleton key={i} className="h-72 rounded-2xl" />
          ))}
        </div>
      ) : plans.isError ? (
        <ErrorState onRetry={() => void plans.refetch()} isRetrying={plans.isFetching} />
      ) : !plans.data?.length ? (
        <EmptyState icon={Layers} title={t("pay.plans.emptyTitle")} description={t("pay.plans.emptyText")} />
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {plans.data.map((plan) => (
              <PlanCard key={plan.code} plan={plan} />
            ))}
          </div>
          {plans.data.some((plan) => plan.capabilities.some((c) => c.provisional)) && (
            <p className="mt-4 text-xs text-muted-foreground">{t("pay.plans.provisional")}</p>
          )}
        </>
      )}
    </AppShell>
  );
};

export default Plans;

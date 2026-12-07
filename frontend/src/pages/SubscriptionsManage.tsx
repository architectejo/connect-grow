import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Layers, Loader2, Plus } from "lucide-react";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { PlanForm } from "@/components/giving/PlanForm";
import { AccountShell } from "@/components/layout/AccountShell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCreatePlan, useManagedPlans } from "@/hooks/use-subscriptions";
import { formatPrice } from "@/lib/format";
import { planAccess } from "@/lib/giving";

/** Espace du prestataire ou de l'organisation : formules et abonnés (agrégés). */
const SubscriptionsManage = () => {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const access = planAccess(active);
  const [creating, setCreating] = useState(false);
  const create = useCreatePlan();
  const { data: plans = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useManagedPlans(access.canView);

  if (!access.canView) {
    return (
      <AccountShell>
        <AccessDenied
          title={t("subscriptions.manage.deniedTitle")}
          description={t("subscriptions.manage.denied")}
          action={
            <Button asChild variant="outline">
              <Link to="/profiles">{t("subscriptions.manage.switchProfile")}</Link>
            </Button>
          }
        />
      </AccountShell>
    );
  }

  return (
    <AccountShell>
      <PageHeader
        eyebrow={active.name}
        title={t("subscriptions.manage.title")}
        description={t("subscriptions.manage.description")}
        actions={
          access.canWrite && (
            <Button type="button" onClick={() => setCreating((v) => !v)} aria-expanded={creating}>
              <Plus aria-hidden /> {t("subscriptions.manage.create")}
            </Button>
          )
        }
      />

      {creating && access.canWrite && (
        <section aria-labelledby="new-plan-title" className="mb-6 max-w-2xl rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="new-plan-title" className="mb-4 font-display text-lg font-bold">{t("subscriptions.manage.createTitle")}</h2>
          <PlanForm isPending={create.isPending} error={create.error} onSubmit={(body) => create.mutate(body, { onSuccess: () => setCreating(false) })} />
        </section>
      )}

      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-24 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : plans.length === 0 ? (
        <EmptyState icon={Layers} title={t("subscriptions.manage.empty")} description={t("subscriptions.manage.emptyHint")} />
      ) : (
        <ul className="space-y-3">
          {plans.map((plan) => (
            <li key={plan.id} className="flex flex-col gap-3 rounded-2xl border bg-card p-4 shadow-soft sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className={plan.is_active ? "border-transparent bg-success/10 text-success" : "border-transparent bg-muted text-foreground"}>
                    {plan.is_active ? t("subscriptions.manage.active") : t("subscriptions.manage.inactive")}
                  </Badge>
                  <h2 className="truncate font-bold">{plan.name}</h2>
                </div>
                <p className="font-display font-bold tabular-nums">{t(`giving.perPeriod.${plan.period}`, { price: formatPrice(plan.price, plan.currency) })}</p>
                <p className="text-sm text-muted-foreground">{t("subscriptions.manage.subscribers", { active: plan.active_subscribers, total: plan.subscribers_count })}</p>
              </div>
              <Button asChild variant="outline" size="sm">
                <Link to={`/subscriptions/manage/${plan.id}`}>{t("subscriptions.manage.open")}</Link>
              </Button>
            </li>
          ))}
        </ul>
      )}

      {hasNextPage && (
        <div className="mt-8 flex justify-center">
          <Button variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
            {isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
            {t("giving.loadMore")}
          </Button>
        </div>
      )}
    </AccountShell>
  );
};

export default SubscriptionsManage;

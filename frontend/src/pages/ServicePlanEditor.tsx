import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Loader2 } from "lucide-react";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { SubscriptionStatusBadge } from "@/components/giving/badges";
import { PlanForm } from "@/components/giving/PlanForm";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useManagedPlan, usePlanSubscribers, useUpdatePlan } from "@/hooks/use-subscriptions";
import { httpStatus } from "@/lib/errors";
import { formatLongDate } from "@/lib/format";
import { planAccess, planPath } from "@/lib/giving";

/** Abonnés d'une formule : nom d'affichage, statut et échéance. Jamais d'e-mail, de téléphone ni d'identifiant de compte. */
function Subscribers({ id }: { id: string }) {
  const { t } = useTranslation();
  const query = usePlanSubscribers(id);
  const rows = query.data?.subscribers ?? [];
  return (
    <section aria-labelledby="subscribers-title" className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="subscribers-title" className="font-display text-lg font-bold">{t("subscriptions.manage.subscribersTitle")}</h2>
      <p className="text-xs text-muted-foreground">{t("subscriptions.manage.subscribersNote")}</p>
      {query.isLoading ? (
        <Skeleton className="h-20 rounded-xl" />
      ) : query.isError ? (
        <ErrorState onRetry={() => query.refetch()} isRetrying={query.isFetching} className="py-8" />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("subscriptions.manage.subscribersEmpty")}</p>
      ) : (
        <ul className="divide-y">
          {rows.map((row) => (
            <li key={row.id} className="flex items-start justify-between gap-3 py-2.5 text-sm">
              <div className="min-w-0">
                <p className="font-semibold">{row.subscriber.display_name}</p>
                <p className="text-xs text-muted-foreground">{t("subscriptions.manage.subscriberLine", { date: formatLongDate(row.since) })}</p>
                {row.current_period_end && <p className="text-xs text-muted-foreground">{t("subscriptions.manage.subscriberDue", { date: formatLongDate(row.current_period_end) })}</p>}
              </div>
              <SubscriptionStatusBadge status={row.status} />
            </li>
          ))}
        </ul>
      )}
      {query.hasNextPage && (
        <Button variant="outline" size="sm" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          {query.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
          {t("giving.loadMore")}
        </Button>
      )}
    </section>
  );
}

function Edit({ id }: { id: string }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const access = planAccess(active);
  const { data: plan, isLoading, isError, error, refetch, isFetching } = useManagedPlan(id);
  const update = useUpdatePlan(id);

  if (isLoading) return <Skeleton className="h-96 rounded-2xl" />;
  if (isError && httpStatus(error) === 404) {
    return (
      <AccessDenied
        title={t("subscriptions.manage.notFoundTitle")}
        description={t("subscriptions.manage.notFound")}
        action={<Button asChild variant="outline"><Link to="/subscriptions/manage">{t("subscriptions.manage.backToList")}</Link></Button>}
      />
    );
  }
  if (isError || !plan) return <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />;

  return (
    <div className="space-y-6">
      <PageHeader eyebrow={plan.is_active ? t("subscriptions.manage.active") : t("subscriptions.manage.inactive")} title={plan.name} className="mb-0" />
      {update.isSuccess && (
        <Alert role="status">
          <AlertDescription>{t("subscriptions.manage.saved")}</AlertDescription>
        </Alert>
      )}
      <div className="grid gap-6 xl:grid-cols-[1fr_420px]">
        <section aria-labelledby="plan-form-title" className="rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="plan-form-title" className="mb-4 font-display text-lg font-bold">{t("subscriptions.form.name")}</h2>
          {access.canWrite ? (
            <PlanForm key={`${plan.locked}-${plan.is_active}`} plan={plan} isPending={update.isPending} error={update.error} onSubmit={(body) => update.mutate(body)} />
          ) : (
            <p className="text-sm text-muted-foreground">{t("subscriptions.manage.readOnly")}</p>
          )}
          {plan.is_active && (
            <Button asChild variant="ghost" className="mt-4">
              <Link to={planPath(plan.id)}>{t("subscriptions.manage.viewPublic")}</Link>
            </Button>
          )}
        </section>
        <Subscribers id={plan.id} />
      </div>
    </div>
  );
}

const ServicePlanEditor = () => {
  const { t } = useTranslation();
  const { id = "" } = useParams();
  const { active } = useActiveContext();
  const access = planAccess(active);
  return (
    <AccountShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to="/subscriptions/manage">
          <ArrowLeft aria-hidden /> {t("subscriptions.manage.backToList")}
        </Link>
      </Button>
      {!access.canView ? (
        <AccessDenied
          title={t("subscriptions.manage.deniedTitle")}
          description={t("subscriptions.manage.denied")}
          action={<Button asChild variant="outline"><Link to="/profiles">{t("subscriptions.manage.switchProfile")}</Link></Button>}
        />
      ) : (
        <Edit key={id} id={id} />
      )}
    </AccountShell>
  );
};

export default ServicePlanEditor;

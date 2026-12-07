import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Layers } from "lucide-react";
import type { ServicePlan } from "@/api/types";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useOwnerPlans } from "@/hooks/use-subscriptions";
import { formatPrice } from "@/lib/format";
import { planPath } from "@/lib/giving";

const OWNER_TYPES = ["ORGANIZATION", "PROVIDER"];

function PlanList({ ownerType, ownerId }: { ownerType: string; ownerId: string }) {
  const { t } = useTranslation();
  const { data: plans = [], isLoading, isError, isFetching, refetch } = useOwnerPlans(ownerType, ownerId);
  const ownerName = plans[0]?.owner.display_name;

  return (
    <>
      <PageHeader
        eyebrow={t("subscriptions.eyebrow")}
        title={ownerName ? t("subscriptions.ownerTitle", { name: ownerName }) : t("subscriptions.ownerFallbackTitle")}
        description={t("subscriptions.description")}
      />
      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-44 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : plans.length === 0 ? (
        <EmptyState icon={Layers} title={t("subscriptions.ownerEmpty")} description={t("subscriptions.ownerEmptyHint")} />
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {plans.map((plan: ServicePlan) => (
            <li key={plan.id} className="flex flex-col gap-3 rounded-2xl border bg-card p-5 shadow-soft">
              <h2 className="text-lg font-bold">{plan.name}</h2>
              <p className="font-display text-xl font-extrabold tabular-nums">{t(`giving.perPeriod.${plan.period}`, { price: formatPrice(plan.price, plan.currency) })}</p>
              {plan.description && <p className="whitespace-pre-line text-sm text-muted-foreground">{plan.description}</p>}
              <Button asChild className="mt-auto min-h-11" aria-label={t("subscriptions.chooseNamed", { name: plan.name })}>
                <Link to={planPath(plan.id)}>{t("subscriptions.choose")}</Link>
              </Button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/**
 * `/subscriptions` : explication et accès à « Mes abonnements ». `/subscriptions/owners/:ownerType/:ownerId` : formules d'un
 * prestataire ou d'une organisation (le serveur ne fournit aucune vitrine globale).
 */
const Subscriptions = () => {
  const { t } = useTranslation();
  const { ownerType, ownerId } = useParams();
  const hasOwner = !!ownerType && !!ownerId && OWNER_TYPES.includes(ownerType);

  return (
    <AppShell>
      {hasOwner ? (
        <PlanList ownerType={ownerType} ownerId={ownerId} />
      ) : (
        <>
          <PageHeader
            eyebrow={t("subscriptions.eyebrow")}
            title={t("subscriptions.title")}
            description={t("subscriptions.description")}
            actions={
              <Button asChild>
                <Link to="/subscriptions/mine">{t("subscriptions.seeMine")}</Link>
              </Button>
            }
          />
          <section aria-labelledby="how-title" className="max-w-2xl space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
            <h2 id="how-title" className="font-display text-lg font-bold">{t("subscriptions.howTitle")}</h2>
            <ul className="list-disc space-y-2 pl-5 text-sm text-muted-foreground">
              <li>{t("subscriptions.how.find")}</li>
              <li>{t("subscriptions.how.pay")}</li>
              <li>{t("subscriptions.how.remind")}</li>
            </ul>
            <Button asChild variant="outline">
              <Link to="/businesses">{t("subscriptions.findBusinesses")}</Link>
            </Button>
          </section>
        </>
      )}
    </AppShell>
  );
};

export default Subscriptions;

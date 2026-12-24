import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft } from "lucide-react";
import type { Currency, PaymentInput } from "@/api/types";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { ErrorState, UserAvatar } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useServicePlan, useSubscribe } from "@/hooks/use-subscriptions";
import { loginPath } from "@/lib/auth-paths";
import { httpStatus } from "@/lib/errors";
import { formatPrice } from "@/lib/format";
import { describeGivingError, ownerPlansPath, planPath, subscriptionPath } from "@/lib/giving";
import { sellerPath } from "@/lib/post";
import NotFound from "./NotFound";

function Subscribe({ id, currency, price }: { id: string; currency: Currency; price: string }) {
  const navigate = useNavigate();
  const subscribe = useSubscribe(id);
  const submit = (_currency: Currency, payment: PaymentInput) =>
    subscribe.mutate({ payment }, { onSuccess: (created) => navigate(subscriptionPath(created.id)) });
  return (
    <PaymentForm
      prices={[{ currency, amount: price }]}
      purchasableCurrencies={[currency]}
      isPending={subscribe.isPending}
      error={subscribe.error}
      describeError={(error) => describeGivingError(error, currency)}
      onSubmit={submit}
    />
  );
}

/** Fiche d'une formule : le prix vient du serveur et n'est jamais envoyé ; l'abonnement n'est actif qu'après confirmation. */
const ServicePlanPage = () => {
  const { t } = useTranslation();
  const { id = "" } = useParams();
  const { isAuthenticated } = useAuth();
  const { data: plan, isLoading, isError, error, refetch, isFetching } = useServicePlan(id);

  if (isError && httpStatus(error) === 404) return <NotFound />;

  // Organisation : onglet Abonnements de sa page, par l'adresse du vendeur qui se replie sur le profil quand la page n'est pas
  // publique (organisation dormante). Prestataire : liste dédiée de ses formules.
  const backPath = !plan
    ? "/subscriptions"
    : plan.owner.type === "ORGANIZATION"
      ? `${sellerPath("ORGANIZATION", plan.owner.id)}?tab=subscriptions`
      : ownerPlansPath(plan.owner.type, plan.owner.id);

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to={backPath}>
          <ArrowLeft aria-hidden /> {t("subscriptions.plan.back")}
        </Link>
      </Button>
      {isLoading ? (
        <Skeleton className="h-72 max-w-xl rounded-2xl" />
      ) : isError || !plan ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : (
        <div className="mx-auto max-w-xl space-y-5">
          <header className="space-y-2">
            <h1 className="text-balance text-2xl font-extrabold md:text-3xl">{plan.name}</h1>
            <div className="flex items-center gap-3">
              <UserAvatar src={plan.owner.photo} name={plan.owner.display_name} size="sm" shape="square" />
              <p className="text-sm">
                <span className="text-muted-foreground">{t("subscriptions.offeredBy")} </span>
                <Link to={sellerPath(plan.owner.type, plan.owner.id)} className="font-semibold hover:underline">
                  {plan.owner.display_name}
                </Link>
              </p>
            </div>
          </header>
          <section className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
            <p className="flex items-baseline justify-between gap-3">
              <span className="text-sm font-medium">{t("subscriptions.plan.price")}</span>
              <span className="font-display text-xl font-extrabold tabular-nums">{t(`giving.perPeriod.${plan.period}`, { price: formatPrice(plan.price, plan.currency) })}</span>
            </p>
            {plan.description && <p className="whitespace-pre-line text-sm text-muted-foreground">{plan.description}</p>}
            <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
              <li>{t("subscriptions.plan.noFees")}</li>
              <li>{t("subscriptions.plan.fixedPrice")}</li>
              <li>{t("subscriptions.plan.noAutoDebit")}</li>
            </ul>
          </section>
          <section aria-labelledby="subscribe-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
            <h2 id="subscribe-title" className="font-display text-lg font-bold">{t("subscriptions.plan.subscribeTitle")}</h2>
            {!plan.is_active ? (
              <Alert>
                <AlertDescription>{t("subscriptions.plan.inactive")}</AlertDescription>
              </Alert>
            ) : !isAuthenticated ? (
              <Button asChild className="min-h-12 w-full">
                <Link to={loginPath(planPath(plan.id))}>{t("subscriptions.plan.loginToSubscribe")}</Link>
              </Button>
            ) : (
              <Subscribe id={plan.id} currency={plan.currency} price={plan.price} />
            )}
          </section>
        </div>
      )}
    </AppShell>
  );
};

export default ServicePlanPage;

import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCreatePurchase, usePlans } from "@/hooks/use-billing";
import { billingAccess, openObjectPath } from "@/lib/billing";

/** Achat d'un plan pour le profil actif. La confirmation vient ensuite du serveur, sur l'écran de suivi. */
function Checkout() {
  const { t } = useTranslation();
  const { code } = useParams();
  const navigate = useNavigate();
  const { active } = useActiveContext();
  const plans = usePlans();
  const purchase = useCreatePurchase();

  if (plans.isLoading) return <Skeleton className="h-96 rounded-2xl" />;
  if (plans.isError) return <ErrorState onRetry={() => void plans.refetch()} isRetrying={plans.isFetching} />;
  const plan = plans.data?.find((item) => item.code === code);
  if (!plan) {
    return (
      <EmptyState
        title={t("pay.errors.product_not_found")}
        action={
          <Button asChild variant="outline">
            <Link to="/plans">{t("pay.plans.back")}</Link>
          </Button>
        }
      />
    );
  }

  const eligible = plan.eligible_holder_types.includes(active.type);
  const profile = active.type === "USER" ? t("context.personalProfile") : active.name;

  return (
    <div className="mx-auto max-w-xl">
      <PageHeader eyebrow={t("pay.checkout.eyebrow")} title={plan.name} description={t("pay.days", { count: plan.period_days })} />
      <p className="mb-5 text-sm">
        {t("pay.checkout.forProfile", { name: profile })}{" "}
        <Link to="/profiles" className="font-semibold text-primary underline">
          {t("pay.checkout.changeProfile")}
        </Link>
      </p>
      {!billingAccess(active).canBuy ? (
        <AccessDenied description={t("pay.errors.permission")} />
      ) : !eligible ? (
        <AccessDenied description={t("pay.errors.holder_not_eligible")} />
      ) : (
        <PaymentForm
          prices={plan.prices}
          purchasableCurrencies={plan.purchasable_currencies}
          isPending={purchase.isPending}
          error={purchase.error}
          onSubmit={(currency, payment) =>
            purchase.mutate(
              { product_code: plan.code, currency, payment },
              {
                onSuccess: (data) => navigate(`/billing/purchases/${data.id}`, { replace: true }),
                onError: (error) => {
                  const open = openObjectPath(error);
                  if (open) navigate(open, { replace: true, state: { alreadyOpen: true } });
                },
              },
            )
          }
        />
      )}
    </div>
  );
}

const PlanCheckout = () => (
  <AccountShell>
    <Checkout />
  </AccountShell>
);

export default PlanCheckout;

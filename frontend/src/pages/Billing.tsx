import type { ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Megaphone, Receipt as ReceiptIcon } from "lucide-react";
import type { Payment, Promotion } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader, StatusBadge } from "@/components/common";
import { PaymentStatusBadge, PromotionStatusBadge } from "@/components/billing/Status";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useEntitlementSummary, usePayments, usePromotions } from "@/hooks/use-billing";
import { useCategories, useCities, useMyPosts } from "@/hooks/use-marketplace";
import { billingAccess } from "@/lib/billing";
import { formatDateTime, formatLongDate, formatPrice } from "@/lib/format";

interface ListState {
  isLoading: boolean;
  isError: boolean;
  isFetching: boolean;
  refetch: () => unknown;
  hasNextPage: boolean;
  fetchNextPage: () => unknown;
  isFetchingNextPage: boolean;
}

/** Les quatre états d'une liste paginée : squelettes, erreur, vide, contenu avec « Voir plus ». */
function BillingList({ state, count, empty, children }: { state: ListState; count: number; empty: ReactNode; children: ReactNode }) {
  const { t } = useTranslation();
  if (state.isLoading) {
    return (
      <div className="space-y-3" role="status" aria-label={t("states.loading")}>
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-24 rounded-2xl" />
        ))}
      </div>
    );
  }
  if (state.isError && count === 0) return <ErrorState onRetry={() => void state.refetch()} isRetrying={state.isFetching} />;
  if (count === 0) return <>{empty}</>;
  return (
    <>
      <ul className="space-y-3">{children}</ul>
      {state.hasNextPage && (
        <Button type="button" variant="outline" className="mt-4 w-full" disabled={state.isFetchingNextPage} onClick={() => void state.fetchNextPage()}>
          {t("pay.list.more")}
        </Button>
      )}
    </>
  );
}

function PaymentRow({ payment }: { payment: Payment }) {
  const { t } = useTranslation();
  const path =
    payment.purpose.type === "ticket"
      ? `/events/orders/${payment.purpose.id}`
      : `/billing/${payment.purpose.type === "plan" ? "purchases" : "promotions"}/${payment.purpose.id}`;
  return (
    <li className="rounded-2xl border bg-card p-4 shadow-soft">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-semibold">{t(`pay.list.purpose.${payment.purpose.type}`)}</p>
          <p className="text-xs text-muted-foreground">
            {payment.reference} · {formatDateTime(payment.created_at)}
          </p>
        </div>
        <PaymentStatusBadge payment={payment} />
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <p className="font-display font-bold tabular-nums">{formatPrice(payment.total_amount, payment.currency)}</p>
        <Button asChild variant="link" className="h-auto p-0">
          <Link to={path} aria-label={t("pay.list.openNamed", { reference: payment.reference })}>
            {t("pay.list.open")}
          </Link>
        </Button>
      </div>
    </li>
  );
}

function Payments() {
  const { t } = useTranslation();
  const query = usePayments();
  return (
    <BillingList
      state={query}
      count={query.data?.length ?? 0}
      empty={<EmptyState icon={ReceiptIcon} title={t("pay.list.noPaymentsTitle")} description={t("pay.list.noPaymentsText")} />}
    >
      {query.data?.map((payment) => <PaymentRow key={payment.id} payment={payment} />)}
    </BillingList>
  );
}

function Promotions() {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const query = usePromotions();
  const myPosts = useMyPosts(!!query.data?.some((p) => p.target.type === "OFFER"));
  const cities = useCities();
  const categories = useCategories();

  const targetName = (promotion: Promotion) => {
    if (promotion.target.title) return promotion.target.title;
    if (promotion.target.type === "ORGANIZATION") return t("pay.sponsored.organization");
    if (promotion.target.type === "EVENT") return t("pay.sponsored.event");
    if (promotion.target.type === "JOB") return t("pay.sponsored.job");
    if (promotion.target.type === "CAMPAIGN") return t("pay.sponsored.campaign");
    return myPosts.data?.find((post) => post.id === promotion.target.id)?.title ?? t("pay.sponsored.offer");
  };
  const targeting = (promotion: Promotion) =>
    [
      cities.data?.find((c) => c.id === promotion.city_id)?.name ?? (promotion.city_id ? undefined : t("pay.promote.allCities")),
      cities.data?.flatMap((c) => c.communes).find((c) => c.id === promotion.commune_id)?.name,
      // Pas de catégorie pour une offre d'emploi ni pour une campagne
      categories.data?.find((c) => c.id === promotion.category_id)?.name ??
        (promotion.category_id || ["JOB", "CAMPAIGN"].includes(promotion.target.type) ? undefined : t("pay.promote.allCategories")),
    ]
      .filter(Boolean)
      .join(" · ");

  return (
    <div className="space-y-3">
      {active.type === "ORGANIZATION" && billingAccess(active).canBuy && (
        <Button asChild variant="outline">
          <Link to={`/promote/organization/${active.id}`}>
            <Megaphone aria-hidden /> {t("pay.list.promoteOrganization")}
          </Link>
        </Button>
      )}
      <BillingList
        state={query}
        count={query.data?.length ?? 0}
        empty={
          <EmptyState
            icon={Megaphone}
            title={t("pay.list.noPromotionsTitle")}
            description={t("pay.list.noPromotionsText")}
            action={
              <Button asChild variant="outline">
                <Link to="/dashboard">{t("pay.list.myOffers")}</Link>
              </Button>
            }
          />
        }
      >
        {query.data?.map((promotion) => (
          <li key={promotion.id} className="rounded-2xl border bg-card p-4 shadow-soft">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate font-semibold">{targetName(promotion)}</p>
                <p className="text-xs text-muted-foreground">
                  {promotion.package.name} · {targeting(promotion)}
                </p>
              </div>
              <StatusBadge kind="sponsored" />
            </div>
            <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-2 text-sm">
              <div className="flex items-center gap-2">
                <dt className="text-muted-foreground">{t("pay.list.promotionLabel")}</dt>
                <dd>
                  <PromotionStatusBadge status={promotion.status} />
                </dd>
              </div>
              {promotion.payment && (
                <div className="flex items-center gap-2">
                  <dt className="text-muted-foreground">{t("pay.list.paymentLabel")}</dt>
                  <dd>
                    <PaymentStatusBadge payment={promotion.payment} />
                  </dd>
                </div>
              )}
            </dl>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm">
              <p className="text-muted-foreground">
                {promotion.funding === "CREDIT" ? t("quota.credit.planCredit") : formatPrice(promotion.price_paid, promotion.currency)}
                {promotion.status === "ACTIVE" && promotion.ends_at && <> · {t("pay.until", { date: formatLongDate(promotion.ends_at) })}</>}
              </p>
              <div className="flex items-center gap-3">
                {promotion.starts_at && (
                  <Button asChild variant="link" className="h-auto p-0">
                    <Link to={`/stats/promotions/${promotion.id}`}>{t("statsPage.open")}</Link>
                  </Button>
                )}
                <Button asChild variant="link" className="h-auto p-0">
                  <Link to={`/billing/promotions/${promotion.id}`}>{t("pay.list.open")}</Link>
                </Button>
              </div>
            </div>
          </li>
        ))}
      </BillingList>
    </div>
  );
}

/** Plan en cours du profil actif, tel que le serveur le donne. */
function CurrentPlan() {
  const { t } = useTranslation();
  const summary = useEntitlementSummary();
  if (summary.isLoading) return <Skeleton className="h-20 rounded-2xl" />;
  if (summary.isError) return <ErrorState onRetry={() => void summary.refetch()} isRetrying={summary.isFetching} />;
  const current = summary.data?.current_entitlements?.find((item) => item.status === "ACTIVE");
  const name = current && (summary.data?.capabilities.find((c) => c.source?.product_code === current.product_code)?.source?.product_name ?? current.product_code);
  return (
    <section className="flex flex-col gap-3 rounded-2xl border bg-card p-5 shadow-soft sm:flex-row sm:items-center sm:justify-between">
      <div>
        <h2 className="text-sm font-semibold text-muted-foreground">{t("pay.list.currentPlan")}</h2>
        <p className="font-display text-lg font-bold">{name ?? t("pay.list.noPlan")}</p>
        {current?.expires_at && <p className="text-sm text-muted-foreground">{t("pay.until", { date: formatLongDate(current.expires_at) })}</p>}
      </div>
      <Button asChild variant="outline">
        <Link to="/plans">{t("pay.list.seePlans")}</Link>
      </Button>
    </section>
  );
}

function BillingContent() {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "promotions" ? "promotions" : "payments";

  return (
    <div className="space-y-5">
      <PageHeader title={t("pay.list.title")} className="mb-0" />
      {!billingAccess(active).canView ? (
        <AccessDenied description={t("pay.list.denied")} />
      ) : (
        <>
          <CurrentPlan />
          <Tabs value={tab} onValueChange={(value) => setParams({ tab: value }, { replace: true })}>
            <TabsList className="w-full sm:w-auto">
              <TabsTrigger value="payments" className="flex-1">
                {t("pay.list.payments")}
              </TabsTrigger>
              <TabsTrigger value="promotions" className="flex-1">
                {t("pay.list.promotions")}
              </TabsTrigger>
            </TabsList>
            <TabsContent value="payments">
              <Payments />
            </TabsContent>
            <TabsContent value="promotions">
              <Promotions />
            </TabsContent>
          </Tabs>
        </>
      )}
    </div>
  );
}

const Billing = () => (
  <AccountShell>
    <BillingContent />
  </AccountShell>
);

export default Billing;

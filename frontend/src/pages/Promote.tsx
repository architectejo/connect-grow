import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Megaphone } from "lucide-react";
import type { PromotionTargetType } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader, StatusBadge } from "@/components/common";
import { Choices } from "@/components/billing/Choices";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { AccountShell } from "@/components/layout/AccountShell";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCreatePromotion, usePromotionPackages } from "@/hooks/use-billing";
import { useCategories, useCities, useMyPosts } from "@/hooks/use-marketplace";
import { billingAccess, openObjectPath } from "@/lib/billing";
import { formatPrice } from "@/lib/format";
import NotFound from "./NotFound";

const ALL = "all";

function TargetingSelect({ id, label, allLabel, value, onChange, options }: {
  id: string;
  label: string;
  allLabel: string;
  value: string;
  onChange: (value: string) => void;
  options: { id: string; name: string }[];
}) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value || ALL} onValueChange={(v) => onChange(v === ALL ? "" : v)}>
        <SelectTrigger id={id}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent className="max-h-80">
          <SelectItem value={ALL}>{allLabel}</SelectItem>
          {options.map((option) => (
            <SelectItem key={option.id} value={option.id}>
              {option.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

function PromoteForm({ targetType, targetId }: { targetType: PromotionTargetType; targetId: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { active } = useActiveContext();
  const packages = usePromotionPackages();
  const cities = useCities();
  const categories = useCategories();
  // Titre de l'offre pris dans « mes offres » : ouvrir la fiche compterait une vue
  const myPosts = useMyPosts(targetType === "OFFER");
  const promotion = useCreatePromotion();
  const [code, setCode] = useState("");
  const [city, setCity] = useState("");
  const [category, setCategory] = useState("");

  if (packages.isLoading) return <Skeleton className="h-96 rounded-2xl" />;
  if (packages.isError) return <ErrorState onRetry={() => void packages.refetch()} isRetrying={packages.isFetching} />;
  const list = packages.data ?? [];
  const selected = list.find((item) => item.code === code) ?? list[0];
  if (!selected) return <EmptyState icon={Megaphone} title={t("pay.promote.emptyTitle")} description={t("pay.promote.emptyText")} />;

  const targetName =
    targetType === "OFFER"
      ? myPosts.data?.find((post) => post.id === targetId)?.title
      : active.type === "ORGANIZATION" && active.id === targetId
        ? active.name
        : undefined;
  const wrongProfile = targetType === "ORGANIZATION" && !(active.type === "ORGANIZATION" && active.id === targetId);

  return (
    <div className="mx-auto max-w-xl">
      <PageHeader
        eyebrow={t(targetType === "OFFER" ? "pay.promote.offerEyebrow" : "pay.promote.organizationEyebrow")}
        title={targetName ?? t("pay.promote.title")}
        description={t("pay.promote.description")}
      />
      <div className="mb-5 flex items-start gap-3 rounded-xl border-2 border-dashed border-sun bg-sun/10 p-4 text-sm">
        <StatusBadge kind="sponsored" />
        <p>{t("pay.promote.sponsoredNote")}</p>
      </div>

      {wrongProfile ? (
        <AccessDenied
          description={t("pay.promote.wrongProfile")}
          action={
            <Link to="/profiles" className="font-semibold text-primary underline">
              {t("pay.checkout.changeProfile")}
            </Link>
          }
        />
      ) : !billingAccess(active).canBuy ? (
        <AccessDenied description={t("pay.errors.permission")} />
      ) : (
        <div className="space-y-5">
          <Choices
            legend={t("pay.promote.package")}
            value={selected.code}
            onChange={setCode}
            disabled={promotion.isPending}
            options={list.map((item) => ({
              value: item.code,
              label: item.name,
              hint: `${t("pay.days", { count: item.duration_days })} · ${item.prices.map((p) => formatPrice(p.amount, p.currency)).join(" · ")}`,
            }))}
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <TargetingSelect
              id="promo-city"
              label={t("pay.promote.city")}
              allLabel={t("pay.promote.allCities")}
              value={city}
              onChange={setCity}
              options={cities.data ?? []}
            />
            <TargetingSelect
              id="promo-category"
              label={t("pay.promote.category")}
              allLabel={t("pay.promote.allCategories")}
              value={category}
              onChange={setCategory}
              options={categories.data ?? []}
            />
          </div>
          <PaymentForm
            prices={selected.prices}
            purchasableCurrencies={selected.purchasable_currencies}
            isPending={promotion.isPending}
            error={promotion.error}
            onSubmit={(currency, payment) =>
              promotion.mutate(
                {
                  target_type: targetType,
                  target_id: targetId,
                  package_code: selected.code,
                  currency,
                  city_id: city || null,
                  category_id: category || null,
                  payment,
                },
                {
                  onSuccess: (data) => navigate(`/billing/promotions/${data.id}`, { replace: true }),
                  onError: (error) => {
                    const open = openObjectPath(error);
                    if (open) navigate(open, { replace: true, state: { alreadyOpen: true } });
                  },
                },
              )
            }
          />
        </div>
      )}
    </div>
  );
}

const Promote = () => {
  const { targetType, id } = useParams();
  const type: PromotionTargetType | null = targetType === "offer" ? "OFFER" : targetType === "organization" ? "ORGANIZATION" : null;
  if (!type || !id) return <NotFound />;
  return (
    <AccountShell>
      <PromoteForm targetType={type} targetId={id} />
    </AccountShell>
  );
};

export default Promote;

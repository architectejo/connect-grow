import { useId, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Megaphone } from "lucide-react";
import type { PromotionBody, PromotionFunding, PromotionTargetType } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader, StatusBadge } from "@/components/common";
import { CommuneSelect } from "@/components/common/CommuneSelect";
import { Choices } from "@/components/billing/Choices";
import { CreditBalance, CreditSubmit } from "@/components/billing/CreditFunding";
import { PaymentForm } from "@/components/billing/PaymentForm";
import { AccountShell } from "@/components/layout/AccountShell";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCreatePromotion, usePromotionPackages, usePromotionTarget } from "@/hooks/use-billing";
import { useCategories, useCities, useMyPosts } from "@/hooks/use-marketplace";
import { useCredits } from "@/hooks/use-quota";
import { billingAccess, describeBillingError, keepsIdempotencyKey, openObjectPath } from "@/lib/billing";
import { formatDateTime, formatPrice } from "@/lib/format";
import { httpStatus } from "@/lib/errors";
import { includesNoCredit, lacksCredits, quotaDenial } from "@/lib/quota";
import NotFound from "./NotFound";

const ALL = "all";

const EYEBROW_KEYS: Record<PromotionTargetType, string> = {
  OFFER: "pay.promote.offerEyebrow",
  ORGANIZATION: "pay.promote.organizationEyebrow",
  EVENT: "pay.promote.eventEyebrow",
  JOB: "pay.promote.jobEyebrow",
  CAMPAIGN: "pay.promote.campaignEyebrow",
};

/** Préfixe des textes propres à une cible tenue par un autre domaine. */
const REMOTE_KEYS: Partial<Record<PromotionTargetType, string>> = { EVENT: "event", JOB: "job", CAMPAIGN: "campaign" };

/** Segment d'adresse `/promote/:targetType/:id` → type de cible du contrat. */
const TARGET_TYPES: Record<string, PromotionTargetType> = { offer: "OFFER", organization: "ORGANIZATION", event: "EVENT", job: "JOB", campaign: "CAMPAIGN" };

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
  const isEvent = targetType === "EVENT";
  const isJob = targetType === "JOB";
  const isCampaign = targetType === "CAMPAIGN";
  // Cibles tenues par un autre domaine : titre, lieu et date sont lus sur `promotions/targets/`
  const isRemote = isEvent || isJob || isCampaign;
  const target = usePromotionTarget(targetType, targetId, isRemote && billingAccess(active).canBuy);
  const promotion = useCreatePromotion();
  const [code, setCode] = useState("");
  const [city, setCity] = useState("");
  const [commune, setCommune] = useState("");
  const [category, setCategory] = useState("");
  const [funding, setFunding] = useState<PromotionFunding>("PAYMENT");
  const credits = useCredits();
  const creditHintId = useId();

  if (packages.isLoading) return <Skeleton className="h-96 rounded-2xl" />;
  if (packages.isError) return <ErrorState onRetry={() => void packages.refetch()} isRetrying={packages.isFetching} />;
  const list = packages.data ?? [];
  const selected = list.find((item) => item.code === code) ?? list[0];
  if (!selected) return <EmptyState icon={Megaphone} title={t("pay.promote.emptyTitle")} description={t("pay.promote.emptyText")} />;

  const targetName = isRemote
    ? target.data?.title
    : targetType === "OFFER"
      ? myPosts.data?.find((post) => post.id === targetId)?.title
      : active.type === "ORGANIZATION" && active.id === targetId
        ? active.name
        : undefined;
  // Un événement ou un emploi ne se cible que là où il a lieu : ailleurs, la promotion ne serait jamais affichée
  const targetCities = isRemote ? (cities.data ?? []).filter((item) => item.id === target.data?.city_id) : (cities.data ?? []);
  const targetCommunes = targetCities.flatMap((item) => item.communes).filter((item) => item.id === target.data?.commune_id);
  const wrongProfile = targetType === "ORGANIZATION" && !(active.type === "ORGANIZATION" && active.id === targetId);
  // Crédit proposé seulement pour une formule qui a un coût en crédits (ECA-03) ; la promotion reste « Sponsorisé ».
  // Formule du compte sans aucun crédit : « Payer » seul (sauf juste après un refus, dont le texte reste affiché).
  // Pendant la première lecture du solde, rien n'est proposé : l'option n'apparaît pas pour disparaître aussitôt.
  // Réponse perdue (réseau, serveur) : le crédit a peut-être été pris par CETTE demande, qui doit pouvoir repartir
  const outcomeUnknown = !!promotion.error && keepsIdempotencyKey(promotion.error);
  const noCredit = includesNoCredit(credits.quota) && !quotaDenial(promotion.error) && !outcomeUnknown;
  const creditsOffered = !noCredit && !credits.isLoading;
  const creditCost = creditsOffered && typeof selected.credit_cost === "number" && selected.credit_cost > 0 ? selected.credit_cost : null;
  const hasCreditable = list.some((item) => !!item.credit_cost);
  const mode: PromotionFunding = creditCost === null ? "PAYMENT" : funding;
  const creditBlocked = creditCost !== null && lacksCredits(credits.quota, creditCost) && !outcomeUnknown;
  const body = {
    target_type: targetType,
    target_id: targetId,
    package_code: selected.code,
    city_id: city || null,
    commune_id: commune || null,
    category_id: category || null,
  };
  // Changer de ville retire une commune qui n'en fait pas partie
  const selectCity = (value: string) => {
    setCity(value);
    if (value && !cities.data?.find((item) => item.id === value)?.communes.some((item) => item.id === commune)) setCommune("");
  };
  // Choisir une commune renseigne sa ville
  const selectCommune = (value: string) => {
    setCommune(value);
    const owner = cities.data?.find((item) => item.communes.some((c) => c.id === value));
    if (owner) setCity(owner.id);
  };
  const selectPackage = (value: string) => {
    // Le refus affiché concernait l'autre formule ; la clé d'idempotence, elle, reste gardée par le hook
    promotion.reset();
    setCode(value);
    const cost = list.find((item) => item.code === value)?.credit_cost;
    if (!cost || lacksCredits(credits.quota, cost)) setFunding("PAYMENT");
  };
  const submit = (request: PromotionBody) =>
    promotion.mutate(request, {
      onSuccess: (data) => navigate(`/billing/promotions/${data.id}`, { replace: true }),
      onError: (error) => {
        const open = openObjectPath(error);
        if (open) navigate(open, { replace: true, state: { alreadyOpen: true } });
      },
    });

  return (
    <div className="mx-auto max-w-xl">
      <PageHeader
        eyebrow={t(EYEBROW_KEYS[targetType])}
        title={targetName ?? t("pay.promote.title")}
        description={t(hasCreditable && creditsOffered ? "quota.credit.description" : "pay.promote.description")}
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
      ) : isRemote && target.isLoading ? (
        <Skeleton className="h-96 rounded-2xl" />
      ) : isRemote && target.isError && [403, 404, 409].includes(httpStatus(target.error) ?? 0) ? (
        <AccessDenied description={describeBillingError(target.error)} />
      ) : isRemote && !target.data ? (
        <ErrorState onRetry={() => void target.refetch()} isRetrying={target.isFetching} />
      ) : isRemote && !target.data?.promotable ? (
        <AccessDenied description={t(`pay.promote.${REMOTE_KEYS[targetType]}Unavailable`)} />
      ) : (
        <div className="space-y-5">
          {target.data?.date && (
            <p className="rounded-xl border bg-card p-4 text-sm">
              {t(`pay.promote.${REMOTE_KEYS[targetType]}Note`, { date: formatDateTime(target.data.date) })}
            </p>
          )}
          <Choices
            legend={t("pay.promote.package")}
            value={selected.code}
            onChange={selectPackage}
            disabled={promotion.isPending}
            options={list.map((item) => ({
              value: item.code,
              label: item.name,
              // La formule d'un jour court sur 24 heures à partir de son activation, pas sur une journée civile
              hint: `${item.duration_days === 1 ? t("pay.hours24") : t("pay.days", { count: item.duration_days })} · ${item.prices.map((p) => formatPrice(p.amount, p.currency)).join(" · ")}`,
            }))}
          />
          <div className="grid gap-4 sm:grid-cols-2">
            {/* Campagne : ni ville, ni commune, ni catégorie */}
            {!isCampaign && (
              <TargetingSelect
                id="promo-city"
                label={t("pay.promote.city")}
                allLabel={t("pay.promote.allCities")}
                value={city}
                onChange={selectCity}
                options={targetCities}
              />
            )}
            {/* Emploi : ni commune ni catégorie (`allows_category` faux) */}
            {isJob || isCampaign ? null : isEvent ? (
              <TargetingSelect
                id="promo-commune"
                label={t("pay.promote.commune")}
                allLabel={t("pay.promote.allCommunes")}
                value={commune}
                onChange={selectCommune}
                options={targetCommunes}
              />
            ) : (
              <>
                <div className="space-y-1.5">
                  <Label htmlFor="promo-commune">{t("pay.promote.commune")}</Label>
                  <CommuneSelect id="promo-commune" value={commune} cityId={city || undefined} onChange={selectCommune} />
                </div>
                <TargetingSelect
                  id="promo-category"
                  label={t("pay.promote.category")}
                  allLabel={t("pay.promote.allCategories")}
                  value={category}
                  onChange={setCategory}
                  options={categories.data ?? []}
                />
              </>
            )}
          </div>
          {commune && <p className="text-sm text-muted-foreground">{t(isEvent ? "pay.promote.eventCommuneNote" : "pay.promote.communeNote")}</p>}
          {hasCreditable && (
            <CreditBalance
              state={credits}
              cost={creditCost}
              hintId={creditHintId}
              discreet={noCredit}
              canBuy={billingAccess(active).canBuy}
              isOrganization={active.type === "ORGANIZATION"}
            />
          )}
          {creditCost !== null && (
            <Choices
              legend={t("quota.credit.funding")}
              value={mode}
              onChange={(value) => {
                promotion.reset();
                setFunding(value as PromotionFunding);
              }}
              disabled={promotion.isPending}
              options={[
                { value: "PAYMENT", label: t("quota.credit.pay"), hint: t("quota.credit.payHint") },
                {
                  value: "CREDIT",
                  label: t("quota.credit.use", { count: creditCost }),
                  disabled: creditBlocked,
                  describedBy: creditBlocked ? creditHintId : undefined,
                },
              ]}
            />
          )}
          {mode === "CREDIT" && creditCost !== null ? (
            <CreditSubmit
              cost={creditCost}
              blocked={creditBlocked}
              isPending={promotion.isPending}
              error={promotion.error}
              hintId={creditHintId}
              onSubmit={() =>
                // Ni opérateur ni numéro ; la devise suit le contrat actuel de la route et ne débite rien
                submit({ ...body, funding: "CREDIT", currency: selected.purchasable_currencies.includes("USD") ? "USD" : (selected.prices[0]?.currency ?? "USD") })
              }
            />
          ) : (
            <PaymentForm
              prices={selected.prices}
              purchasableCurrencies={selected.purchasable_currencies}
              isPending={promotion.isPending}
              error={promotion.error}
              onSubmit={(currency, payment) => submit({ ...body, currency, payment })}
            />
          )}
        </div>
      )}
    </div>
  );
}

const Promote = () => {
  const { targetType, id } = useParams();
  const type = targetType && Object.prototype.hasOwnProperty.call(TARGET_TYPES, targetType) ? TARGET_TYPES[targetType] : null;
  if (!type || !id) return <NotFound />;
  return (
    <AccountShell>
      <PromoteForm targetType={type} targetId={id} />
    </AccountShell>
  );
};

export default Promote;

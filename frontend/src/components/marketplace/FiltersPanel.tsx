import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type { OrganizationType, PostFilters } from "@/api/types";
import { CommuneSelect } from "@/components/common/CommuneSelect";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useDebouncedCallback } from "@/hooks/use-debounced-callback";
import { useFeatures } from "@/hooks/use-features";
import { useCities } from "@/hooks/use-marketplace";
import { cn } from "@/lib/utils";
import type { SetFilters } from "./use-post-filters";

interface FiltersPanelProps {
  filters: PostFilters;
  onChange: SetFilters;
  className?: string;
}

const ALL = "all";
const PRICE_DEBOUNCE = 600;
const ORG_TYPES: OrganizationType[] = ["ENTREPRISE", "BOUTIQUE", "ONG", "ORGANISATEUR_EVENEMENTS"];
const CONDITIONS = ["NEUF", "OCCASION", "RECONDITIONNE"] as const;
const MIN_RATINGS = ["3", "4", "4.5"];

/** Groupe de boutons à choix unique. */
function ChoiceGroup({
  label,
  options,
  value,
  onSelect,
  hint,
}: {
  label: string;
  options: { value: string; label: string }[];
  value: string;
  onSelect: (value: string) => void;
  hint?: string;
}) {
  return (
    <fieldset className="space-y-2.5">
      <legend className="text-sm font-semibold text-foreground">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => {
          const selected = value === option.value;
          return (
            <button
              key={option.value || ALL}
              type="button"
              aria-pressed={selected}
              onClick={() => onSelect(option.value)}
              className={cn(
                "rounded-full border px-3.5 py-1.5 text-sm font-medium transition-colors",
                selected
                  ? "border-primary bg-primary text-primary-foreground"
                  : "bg-card text-foreground hover:border-primary/40 hover:bg-primary/5",
              )}
            >
              {option.label}
            </button>
          );
        })}
      </div>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </fieldset>
  );
}

/** Filtres de recherche (CDC 3.3). Chaque changement met à jour l'URL, donc les résultats. */
export function FiltersPanel({ filters, onChange, className }: FiltersPanelProps) {
  const { t } = useTranslation();
  const { exchangeEnabled } = useFeatures();
  const { data: cities = [] } = useCities();
  const id = useId();
  const [priceMin, setPriceMin] = useState(filters.price_min ?? "");
  const [priceMax, setPriceMax] = useState(filters.price_max ?? "");
  const hasPrice = !!(filters.price_min || filters.price_max);

  const applyPrices = (min: string, max: string) => {
    if (min === (filters.price_min ?? "") && max === (filters.price_max ?? "")) return;
    const any = !!(min || max);
    onChange(
      {
        price_min: min || undefined,
        price_max: max || undefined,
        // La fourchette porte sur une devise ; une offre « Sur devis » n'a pas de prix à comparer
        ...(any ? { currency: filters.currency || "USD" } : {}),
        ...(any && filters.quote_only === "true" ? { quote_only: undefined } : {}),
      },
      { replace: true },
    );
  };
  const { run, cancel } = useDebouncedCallback(applyPrices, PRICE_DEBOUNCE);

  // L'URL fait foi (retour arrière, réinitialisation, puce retirée) : la saisie en attente est abandonnée
  useEffect(() => {
    cancel();
    setPriceMin(filters.price_min ?? "");
    setPriceMax(filters.price_max ?? "");
  }, [filters.price_min, filters.price_max, cancel]);

  const applyNow = () => {
    cancel();
    applyPrices(priceMin, priceMax);
  };
  const onPriceKey = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      e.preventDefault();
      applyNow();
    }
  };

  const selectCity = (value: string) => {
    const city = value === ALL ? undefined : value;
    const communeKept = !city || cities.find((c) => c.id === city)?.communes.some((c) => c.id === filters.commune);
    onChange({ city, ...(communeKept ? {} : { commune: undefined }) });
  };

  const all = { value: "", label: t("marketplace.filter.all") };
  const showOrgType = !filters.seller_type || filters.seller_type === "ORGANIZATION";

  return (
    <div className={cn("space-y-7", className)}>
      <div className="space-y-2.5">
        <Label htmlFor={`${id}-city`} className="text-sm font-semibold">
          {t("marketplace.filter.city")}
        </Label>
        <Select value={filters.city || ALL} onValueChange={selectCity}>
          <SelectTrigger id={`${id}-city`} className="h-11 rounded-xl">
            <SelectValue />
          </SelectTrigger>
          <SelectContent className="max-h-80 rounded-xl">
            <SelectItem value={ALL}>{t("marketplace.filter.allCities")}</SelectItem>
            {cities.map((city) => (
              <SelectItem key={city.id} value={city.id}>
                {city.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2.5">
        <Label htmlFor={`${id}-commune`} className="text-sm font-semibold">
          {t("marketplace.filter.commune")}
        </Label>
        <CommuneSelect
          id={`${id}-commune`}
          value={filters.commune ?? ""}
          cityId={filters.city}
          onChange={(commune) => onChange({ commune })}
          className="h-11 rounded-xl"
        />
      </div>

      <div className="space-y-3">
        <fieldset className="space-y-2.5">
          <legend className="text-sm font-semibold text-foreground">{t("marketplace.filter.price")}</legend>
          <div className="grid grid-cols-2 gap-2">
            <Input
              type="number"
              inputMode="numeric"
              min={0}
              placeholder={t("marketplace.filter.min")}
              aria-label={t("marketplace.filter.minLabel")}
              value={priceMin}
              onChange={(e) => {
                setPriceMin(e.target.value);
                run(e.target.value, priceMax);
              }}
              onBlur={applyNow}
              onKeyDown={onPriceKey}
              className="h-11 rounded-xl"
            />
            <Input
              type="number"
              inputMode="numeric"
              min={0}
              placeholder={t("marketplace.filter.max")}
              aria-label={t("marketplace.filter.maxLabel")}
              value={priceMax}
              onChange={(e) => {
                setPriceMax(e.target.value);
                run(priceMin, e.target.value);
              }}
              onBlur={applyNow}
              onKeyDown={onPriceKey}
              className="h-11 rounded-xl"
            />
          </div>
        </fieldset>

        <ChoiceGroup
          label={t("marketplace.filter.currency")}
          options={[
            { value: "", label: t("marketplace.filter.allFeminine") },
            { value: "USD", label: t("marketplace.filter.usd") },
            { value: "CDF", label: t("marketplace.filter.cdf") },
          ]}
          value={filters.currency || (hasPrice ? "USD" : "")}
          // « Toutes » retire aussi la fourchette : elle n'a pas de sens sans devise
          onSelect={(currency) => onChange(currency ? { currency } : { currency: undefined, price_min: undefined, price_max: undefined })}
          hint={t("marketplace.filter.priceHint")}
        />
      </div>

      <ChoiceGroup
        label={t("marketplace.filter.quote")}
        options={[
          all,
          { value: "true", label: t("marketplace.filter.quoteOnly") },
          { value: "false", label: t("marketplace.filter.priced") },
        ]}
        value={filters.quote_only ?? ""}
        onSelect={(quote_only) =>
          onChange({ quote_only, ...(quote_only === "true" ? { price_min: undefined, price_max: undefined } : {}) })
        }
      />

      <ChoiceGroup
        label={t("marketplace.filter.sellerType")}
        options={[
          all,
          { value: "USER", label: t("seller.type.USER") },
          { value: "PROVIDER", label: t("seller.type.PROVIDER") },
          { value: "ORGANIZATION", label: t("context.type.ORGANIZATION") },
        ]}
        value={filters.seller_type ?? ""}
        onSelect={(seller_type) =>
          onChange({ seller_type, ...(seller_type && seller_type !== "ORGANIZATION" ? { org_type: undefined } : {}) })
        }
      />

      {showOrgType && (
        <div className="space-y-2.5">
          <Label htmlFor={`${id}-org-type`} className="text-sm font-semibold">
            {t("marketplace.filter.orgType")}
          </Label>
          <Select value={filters.org_type || ALL} onValueChange={(v) => onChange({ org_type: v === ALL ? undefined : v })}>
            <SelectTrigger id={`${id}-org-type`} className="h-11 rounded-xl">
              <SelectValue />
            </SelectTrigger>
            <SelectContent className="rounded-xl">
              <SelectItem value={ALL}>{t("marketplace.filter.allOrgTypes")}</SelectItem>
              {ORG_TYPES.map((type) => (
                <SelectItem key={type} value={type}>
                  {t(`orgType.${type}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}

      <ChoiceGroup
        label={t("marketplace.filter.condition")}
        options={[all, ...CONDITIONS.map((value) => ({ value, label: t(`badge.${value}`) }))]}
        value={filters.condition ?? ""}
        onSelect={(condition) => onChange({ condition })}
      />

      <ChoiceGroup
        label={t("marketplace.filter.rating")}
        options={[
          all,
          ...MIN_RATINGS.map((value) => ({ value, label: t("marketplace.filter.ratingValue", { value: value.replace(".", ",") }) })),
        ]}
        value={filters.min_rating ?? ""}
        onSelect={(min_rating) => onChange({ min_rating })}
        hint={t("marketplace.filter.ratingHint")}
      />

      {exchangeEnabled && (
        <div className="flex items-center justify-between gap-4 rounded-xl border bg-card p-3.5">
          <Label htmlFor={`${id}-exchangeable`} className="cursor-pointer">
            <span className="block text-sm font-semibold">{t("exchange.filterLabel")}</span>
            <span className="block text-xs font-normal text-muted-foreground">{t("exchange.filterHint")}</span>
          </Label>
          <Switch
            id={`${id}-exchangeable`}
            checked={filters.is_exchangeable === "true"}
            onCheckedChange={(checked) => onChange({ is_exchangeable: checked ? "true" : undefined })}
          />
        </div>
      )}
    </div>
  );
}

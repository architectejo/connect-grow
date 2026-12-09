import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { FileText, ListChecks, Loader2 } from "lucide-react";
import type { TenderFilters } from "@/api/types";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { OrganizationFilterBanner } from "@/components/organization-page/OrganizationFilterBanner";
import { TenderCardItem } from "@/components/tenders/TenderCardItem";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useCategories, useCities } from "@/hooks/use-marketplace";
import { useTenders } from "@/hooks/use-tenders";
import { organizationFromSearch } from "@/lib/organization-filter";
import { cn } from "@/lib/utils";

const ALL = "all";

/** Appels d'offres ouverts (les clos et attribués sur demande). Public : aucune connexion requise pour lire. */
const Tenders = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const { data: cities = [] } = useCities();
  const { data: categories = [] } = useCategories();
  const [searchParams] = useSearchParams();
  const organization = organizationFromSearch(searchParams);
  const [city, setCity] = useState("");
  const [category, setCategory] = useState("");
  const [includeClosed, setIncludeClosed] = useState(false);
  const filters: TenderFilters = { city_id: city, category_id: category, include_closed: includeClosed ? "true" : "", organization };
  const list = useTenders(filters);
  const hasFilter = !!city || !!category;

  return (
    <AppShell>
      <PageHeader
        eyebrow={t("tenders.eyebrow")}
        title={t("tenders.title")}
        description={t("tenders.description")}
        actions={
          isAuthenticated && (
            <Button asChild variant="outline">
              <Link to="/tenders/submissions">
                <ListChecks aria-hidden /> {t("tenders.mine.title")}
              </Link>
            </Button>
          )
        }
      />

      <OrganizationFilterBanner organization={organization} />
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end">
        <div className="space-y-1.5 sm:w-56">
          <Label htmlFor="tenders-city" className="text-sm font-semibold">
            {t("tenders.filters.city")}
          </Label>
          <Select value={city || ALL} onValueChange={(v) => setCity(v === ALL ? "" : v)}>
            <SelectTrigger id="tenders-city" className="h-12 rounded-xl bg-card">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t("tenders.filters.allCities")}</SelectItem>
              {cities.map((c) => (
                <SelectItem key={c.id} value={c.id}>
                  {c.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5 sm:w-56">
          <Label htmlFor="tenders-category" className="text-sm font-semibold">
            {t("tenders.filters.category")}
          </Label>
          <Select value={category || ALL} onValueChange={(v) => setCategory(v === ALL ? "" : v)}>
            <SelectTrigger id="tenders-category" className="h-12 rounded-xl bg-card">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t("tenders.filters.allCategories")}</SelectItem>
              {categories.map((c) => (
                <SelectItem key={c.id} value={c.id}>
                  {c.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <button
          type="button"
          aria-pressed={includeClosed}
          onClick={() => setIncludeClosed((v) => !v)}
          className={cn(
            "min-h-9 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            includeClosed ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
          )}
        >
          {t("tenders.filters.includeClosed")}
        </button>
      </div>

      {list.isLoading ? (
        <div className="grid gap-4 md:grid-cols-2" aria-busy="true">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} className="h-44 rounded-2xl" />
          ))}
        </div>
      ) : list.isError ? (
        <ErrorState onRetry={() => list.refetch()} isRetrying={list.isFetching} />
      ) : (list.data?.tenders.length ?? 0) === 0 ? (
        <EmptyState icon={FileText} title={t("tenders.empty")} description={hasFilter ? t("tenders.emptyFiltered") : t("tenders.emptyHint")} />
      ) : (
        <>
          <p className="mb-3 text-sm text-muted-foreground" aria-live="polite">
            {t("tenders.count", { count: list.data?.count ?? 0 })}
          </p>
          <ul className="grid gap-4 md:grid-cols-2">{list.data?.tenders.map((tender) => <TenderCardItem key={tender.id} tender={tender} />)}</ul>
          {list.hasNextPage && (
            <div className="mt-8 flex justify-center">
              <Button variant="outline" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                {list.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                {t("tenders.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </AppShell>
  );
};

export default Tenders;

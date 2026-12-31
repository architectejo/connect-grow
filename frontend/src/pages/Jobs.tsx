import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Briefcase, ListChecks, Loader2 } from "lucide-react";
import type { ContractType, JobFilters } from "@/api/types";
import { SponsoredResults } from "@/components/billing/SponsoredResults";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { OrganizationFilterBanner } from "@/components/organization-page/OrganizationFilterBanner";
import { JobCard } from "@/components/jobs/JobCard";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useJobOffers } from "@/hooks/use-jobs";
import { useCities } from "@/hooks/use-marketplace";
import { organizationFromSearch } from "@/lib/organization-filter";
import { CONTRACT_TYPES } from "@/lib/recruitment";

const ALL = "all";

/** Offres d'emploi ouvertes des organisations publiques. Public : aucune connexion requise pour lire. */
const Jobs = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const { data: cities = [] } = useCities();
  const [city, setCity] = useState("");
  const [contract, setContract] = useState<ContractType | "">("");
  // Filtre par organisation, posé par les liens de la page publique d'une organisation
  const [searchParams] = useSearchParams();
  const filters: JobFilters = { city_id: city, contract_type: contract, organization: organizationFromSearch(searchParams) };
  const list = useJobOffers(filters);
  const hasFilter = !!city || !!contract;
  // Emplacements « Sponsorisé » : jamais avec un filtre que le serveur n'applique pas aux emplacements (contrat, organisation)
  const sponsorable = !contract && !filters.organization;

  return (
    <AppShell>
      <PageHeader
        eyebrow={t("jobs.eyebrow")}
        title={t("jobs.title")}
        description={t("jobs.description")}
        actions={
          isAuthenticated && (
            <Button asChild variant="outline">
              <Link to="/jobs/applications">
                <ListChecks aria-hidden /> {t("jobs.mine.title")}
              </Link>
            </Button>
          )
        }
      />

      <OrganizationFilterBanner organization={filters.organization ?? ""} />
      <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end">
        <div className="space-y-1.5 sm:w-56">
          <Label htmlFor="jobs-city" className="text-sm font-semibold">
            {t("jobs.filters.city")}
          </Label>
          <Select value={city || ALL} onValueChange={(value) => setCity(value === ALL ? "" : value)}>
            <SelectTrigger id="jobs-city" className="h-12 rounded-xl bg-card">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t("jobs.filters.allCities")}</SelectItem>
              {cities.map((c) => (
                <SelectItem key={c.id} value={c.id}>
                  {c.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5 sm:w-56">
          <Label htmlFor="jobs-contract" className="text-sm font-semibold">
            {t("jobs.filters.contract")}
          </Label>
          <Select value={contract || ALL} onValueChange={(value) => setContract(value === ALL ? "" : (value as ContractType))}>
            <SelectTrigger id="jobs-contract" className="h-12 rounded-xl bg-card">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{t("jobs.filters.allContracts")}</SelectItem>
              {CONTRACT_TYPES.map((type) => (
                <SelectItem key={type} value={type}>
                  {t(`jobs.contract.${type}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        {hasFilter && (
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              setCity("");
              setContract("");
            }}
          >
            {t("jobs.filters.reset")}
          </Button>
        )}
      </div>

      {list.isLoading ? (
        <div className="grid gap-4 md:grid-cols-2" aria-busy="true">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} className="h-44 rounded-2xl" />
          ))}
        </div>
      ) : list.isError ? (
        <ErrorState onRetry={() => list.refetch()} isRetrying={list.isFetching} />
      ) : (list.data?.offers.length ?? 0) === 0 ? (
        <EmptyState icon={Briefcase} title={t("jobs.empty")} description={hasFilter ? t("jobs.emptyFiltered") : t("jobs.emptyHint")} />
      ) : (
        <>
          <p className="mb-3 text-sm text-muted-foreground" aria-live="polite">
            {t("jobs.count", { count: list.data?.count ?? 0 })}
          </p>
          <ul className="grid gap-4 md:grid-cols-2">
            {sponsorable ? (
              <SponsoredResults
                surface="jobs"
                itemAs="li"
                items={list.data?.offers ?? []}
                excludeIds={[]}
                city={city}
                complete={!list.hasNextPage}
              >
                {(offer) => <JobCard offer={offer} />}
              </SponsoredResults>
            ) : (
              list.data?.offers.map((offer) => <JobCard key={offer.id} offer={offer} />)
            )}
          </ul>
          {list.hasNextPage && (
            <div className="mt-8 flex justify-center">
              <Button variant="outline" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                {list.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                {t("jobs.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </AppShell>
  );
};

export default Jobs;

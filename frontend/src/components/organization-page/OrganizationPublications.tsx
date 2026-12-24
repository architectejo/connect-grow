import { useTranslation } from "react-i18next";
import { Briefcase, CalendarDays, FileText, HeartHandshake, Layers, Loader2, type LucideIcon } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/common";
import { EventCardItem } from "@/components/events/EventCardItem";
import { CampaignCardItem } from "@/components/giving/CampaignCardItem";
import { PlanCards } from "@/components/giving/PlanCards";
import { JobCard } from "@/components/jobs/JobCard";
import { TenderCardItem } from "@/components/tenders/TenderCardItem";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCampaigns } from "@/hooks/use-campaigns";
import { useEvents } from "@/hooks/use-events";
import { useJobOffers } from "@/hooks/use-jobs";
import { useOwnerPlans } from "@/hooks/use-subscriptions";
import { useTenders } from "@/hooks/use-tenders";

interface ListShellProps {
  isLoading: boolean;
  isError: boolean;
  isFetching: boolean;
  refetch: () => unknown;
  isEmpty: boolean;
  emptyIcon: LucideIcon;
  emptyTitle: string;
  /** Absents pour une liste fournie en une seule fois (formules d'abonnement). */
  hasNextPage?: boolean;
  isFetchingNextPage?: boolean;
  fetchNextPage?: () => unknown;
  children: React.ReactNode;
}

/** Squelette, erreur avec « Réessayer », état vide discret et « Voir plus » partagés par les onglets de publications. */
function ListShell(p: ListShellProps) {
  const { t } = useTranslation();
  if (p.isLoading) {
    return (
      <div role="status" aria-busy className="grid gap-4 md:grid-cols-2">
        <span className="sr-only">{t("states.loading")}</span>
        {Array.from({ length: 2 }, (_, i) => (
          <Skeleton key={i} className="h-44 rounded-2xl" />
        ))}
      </div>
    );
  }
  if (p.isError) return <ErrorState onRetry={() => void p.refetch()} isRetrying={p.isFetching} />;
  if (p.isEmpty) return <EmptyState icon={p.emptyIcon} title={p.emptyTitle} />;
  return (
    <>
      {p.children}
      {p.hasNextPage && (
        <div className="mt-6 flex justify-center">
          <Button variant="outline" onClick={() => void p.fetchNextPage?.()} disabled={p.isFetchingNextPage}>
            {p.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
            {t("orgPage.publications.loadMore")}
          </Button>
        </div>
      )}
    </>
  );
}

const grid = "grid gap-4 sm:grid-cols-2 lg:grid-cols-3";

export function OrganizationEvents({ orgId }: { orgId: string }) {
  const { t } = useTranslation();
  const q = useEvents({ organization: orgId, when: "upcoming" });
  const events = q.data?.events ?? [];
  return (
    <ListShell {...q} refetch={q.refetch} isEmpty={events.length === 0} emptyIcon={CalendarDays} emptyTitle={t("orgPage.publications.eventsEmpty")} hasNextPage={!!q.hasNextPage}>
      <div className={grid}>
        {events.map((event) => (
          <EventCardItem key={event.id} event={event} />
        ))}
      </div>
    </ListShell>
  );
}

export function OrganizationCampaigns({ orgId }: { orgId: string }) {
  const { t } = useTranslation();
  const q = useCampaigns("active", orgId);
  const campaigns = q.data?.campaigns ?? [];
  return (
    <ListShell {...q} refetch={q.refetch} isEmpty={campaigns.length === 0} emptyIcon={HeartHandshake} emptyTitle={t("orgPage.publications.campaignsEmpty")} hasNextPage={!!q.hasNextPage}>
      <ul className={grid}>
        {campaigns.map((campaign) => (
          <li key={campaign.id} className="flex">
            <div className="flex w-full flex-col">
              <CampaignCardItem campaign={campaign} />
            </div>
          </li>
        ))}
      </ul>
    </ListShell>
  );
}

/**
 * Formules d'abonnement actives (CDC §3.11). La lecture reste ouverte quand l'interrupteur du back-office coupe les
 * souscriptions : le refus (`subscriptions_disabled`) est annoncé par la fiche de la formule, au moment de payer.
 */
export function OrganizationPlans({ orgId }: { orgId: string }) {
  const { t } = useTranslation();
  const q = useOwnerPlans("ORGANIZATION", orgId);
  const plans = q.data ?? [];
  return (
    <ListShell
      isLoading={q.isLoading}
      isError={q.isError}
      isFetching={q.isFetching}
      refetch={q.refetch}
      isEmpty={plans.length === 0}
      emptyIcon={Layers}
      emptyTitle={t("orgPage.publications.plansEmpty")}
    >
      <PlanCards plans={plans} />
    </ListShell>
  );
}

export function OrganizationJobs({ orgId }: { orgId: string }) {
  const { t } = useTranslation();
  const q = useJobOffers({ organization: orgId });
  const offers = q.data?.offers ?? [];
  return (
    <ListShell {...q} refetch={q.refetch} isEmpty={offers.length === 0} emptyIcon={Briefcase} emptyTitle={t("orgPage.publications.jobsEmpty")} hasNextPage={!!q.hasNextPage}>
      <ul className="grid gap-4 md:grid-cols-2">
        {offers.map((offer) => (
          <JobCard key={offer.id} offer={offer} />
        ))}
      </ul>
    </ListShell>
  );
}

export function OrganizationTenders({ orgId }: { orgId: string }) {
  const { t } = useTranslation();
  const q = useTenders({ organization: orgId });
  const tenders = q.data?.tenders ?? [];
  return (
    <ListShell {...q} refetch={q.refetch} isEmpty={tenders.length === 0} emptyIcon={FileText} emptyTitle={t("orgPage.publications.tendersEmpty")} hasNextPage={!!q.hasNextPage}>
      <ul className="grid gap-4 md:grid-cols-2">
        {tenders.map((tender) => (
          <TenderCardItem key={tender.id} tender={tender} />
        ))}
      </ul>
    </ListShell>
  );
}

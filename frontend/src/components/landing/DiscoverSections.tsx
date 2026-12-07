import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowRight } from "lucide-react";
import { EventCardItem } from "@/components/events/EventCardItem";
import { CampaignCardItem } from "@/components/giving/CampaignCardItem";
import { JobCard } from "@/components/jobs/JobCard";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCampaigns } from "@/hooks/use-campaigns";
import { useEvents } from "@/hooks/use-events";
import { useJobOffers } from "@/hooks/use-jobs";

const MAX_ITEMS = 3;
const UPCOMING = { when: "upcoming" } as const;
const NO_FILTER = {};

interface SectionProps {
  title: string;
  seeAllLabel: string;
  to: string;
  isLoading: boolean;
  isError: boolean;
  items: ReactNode[];
}

/** Section d'accueil : 3 éléments au plus ; masquée quand elle est vide ou en erreur (l'accueil ne doit jamais s'alourdir d'un état d'échec). */
function HomeSection({ title, seeAllLabel, to, isLoading, isError, items }: SectionProps) {
  if (isError || (!isLoading && items.length === 0)) return null;
  return (
    <section className="py-8 md:py-10" aria-label={title}>
      <div className="container">
        <div className="mb-5 flex items-end justify-between gap-4">
          <h2 className="text-xl font-extrabold md:text-2xl">{title}</h2>
          <Button asChild variant="outline" className="shrink-0">
            <Link to={to}>
              {seeAllLabel} <ArrowRight aria-hidden />
            </Link>
          </Button>
        </div>
        {isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
            {Array.from({ length: MAX_ITEMS }, (_, i) => (
              <Skeleton key={i} className="h-56 rounded-2xl" />
            ))}
          </div>
        ) : (
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{items}</ul>
        )}
      </div>
    </section>
  );
}

/** Raccourcis de l'accueil vers les événements à venir, les campagnes en cours et les emplois récents. */
const DiscoverSections = () => {
  const { t } = useTranslation();
  const events = useEvents(UPCOMING);
  const campaigns = useCampaigns("active");
  const jobs = useJobOffers(NO_FILTER);

  return (
    <>
      <HomeSection
        title={t("home.upcomingEvents")}
        seeAllLabel={t("home.seeEvents")}
        to="/events"
        isLoading={events.isLoading}
        isError={events.isError}
        items={(events.data?.events ?? []).slice(0, MAX_ITEMS).map((event) => (
          <li key={event.id}>
            <EventCardItem event={event} />
          </li>
        ))}
      />
      <HomeSection
        title={t("home.activeCampaigns")}
        seeAllLabel={t("home.seeCampaigns")}
        to="/campaigns"
        isLoading={campaigns.isLoading}
        isError={campaigns.isError}
        items={(campaigns.data?.campaigns ?? []).slice(0, MAX_ITEMS).map((campaign) => (
          <li key={campaign.id}>
            <CampaignCardItem campaign={campaign} />
          </li>
        ))}
      />
      <HomeSection
        title={t("home.recentJobs")}
        seeAllLabel={t("home.seeJobs")}
        to="/jobs"
        isLoading={jobs.isLoading}
        isError={jobs.isError}
        items={(jobs.data?.offers ?? []).slice(0, MAX_ITEMS).map((offer) => (
          <JobCard key={offer.id} offer={offer} />
        ))}
      />
    </>
  );
};

export default DiscoverSections;

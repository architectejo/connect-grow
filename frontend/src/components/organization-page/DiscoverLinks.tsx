import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Briefcase, CalendarDays, FileText, HeartHandshake, Layers, type LucideIcon } from "lucide-react";
import { useCampaigns } from "@/hooks/use-campaigns";
import { useJobOffers } from "@/hooks/use-jobs";
import { ownerPlansPath } from "@/lib/giving";

interface DiscoverLinksProps {
  orgId: string;
  orgType?: string | null;
}

/**
 * Raccourcis de la page publique d'une organisation vers ses autres espaces (événements, emplois, appels d'offres,
 * campagnes, formules d'abonnement). Les emplois et campagnes n'apparaissent que si l'organisation en a.
 */
export function DiscoverLinks({ orgId, orgType }: DiscoverLinksProps) {
  const { t } = useTranslation();
  const isNgo = orgType === "ONG";
  const jobs = useJobOffers({ organization: orgId });
  const campaigns = useCampaigns("active", isNgo ? orgId : "");
  const hasJobs = (jobs.data?.count ?? 0) > 0;
  const hasCampaigns = isNgo && (campaigns.data?.count ?? 0) > 0;

  const links: { to: string; label: string; icon: LucideIcon }[] = [
    { to: `/events?organization=${orgId}`, label: t("orgPage.discover.events"), icon: CalendarDays },
    ...(hasJobs ? [{ to: `/jobs?organization=${orgId}`, label: t("orgPage.discover.jobs"), icon: Briefcase }] : []),
    { to: `/tenders?organization=${orgId}`, label: t("orgPage.discover.tenders"), icon: FileText },
    ...(hasCampaigns ? [{ to: `/campaigns?organization=${orgId}`, label: t("orgPage.discover.campaigns"), icon: HeartHandshake }] : []),
    { to: ownerPlansPath("ORGANIZATION", orgId), label: t("orgPage.discover.plans"), icon: Layers },
  ];

  return (
    <section aria-labelledby="org-discover-title" className="mt-8">
      <h2 id="org-discover-title" className="mb-3 text-lg font-extrabold">
        {t("orgPage.discover.title")}
      </h2>
      <ul className="flex flex-wrap gap-2">
        {links.map(({ to, label, icon: Icon }) => (
          <li key={to}>
            <Link
              to={to}
              className="inline-flex items-center gap-2 rounded-full border bg-card px-4 py-2 text-sm font-semibold transition-colors hover:bg-secondary"
            >
              <Icon className="h-4 w-4" aria-hidden />
              {label}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarClock, MapPin } from "lucide-react";
import type { JobOfferCard } from "@/api/types";
import { OrganizationLine } from "@/components/recruitment/OrganizationLine";
import { Pill } from "@/components/recruitment/Pill";
import { formatDeadline } from "@/lib/recruitment";

/** Carte d'une offre d'emploi : intitulé, organisation, contrat, ville, date limite. */
export function JobCard({ offer }: { offer: JobOfferCard }) {
  const { t } = useTranslation();
  return (
    <li className="flex flex-col gap-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone="bg-primary/10 text-primary">{offer.contract_type_label}</Pill>
        {!offer.is_open && <Pill tone="bg-muted text-muted-foreground">{t("jobs.closed")}</Pill>}
      </div>
      <h3 className="text-lg font-bold leading-snug">
        <Link to={`/jobs/${offer.id}`} className="hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {offer.title}
        </Link>
      </h3>
      <OrganizationLine organization={offer.organization} />
      <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-muted-foreground">
        {offer.city && (
          <div className="flex items-center gap-1.5">
            <dt className="sr-only">{t("jobs.city")}</dt>
            <MapPin className="h-4 w-4" aria-hidden />
            <dd>{offer.city.name}</dd>
          </div>
        )}
        <div className="flex items-center gap-1.5">
          <dt className="sr-only">{t("jobs.deadline")}</dt>
          <CalendarClock className="h-4 w-4" aria-hidden />
          <dd>{t("jobs.deadlineOn", { date: formatDeadline(offer.deadline, t("recruitment.at")) })}</dd>
        </div>
      </dl>
    </li>
  );
}

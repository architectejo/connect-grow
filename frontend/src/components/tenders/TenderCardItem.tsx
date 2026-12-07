import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarClock, MapPin, Tag } from "lucide-react";
import type { TenderCard } from "@/api/types";
import { OrganizationLine } from "@/components/recruitment/OrganizationLine";
import { Pill } from "@/components/recruitment/Pill";
import { TENDER_TONE, formatDeadline } from "@/lib/recruitment";

/** Carte d'un appel d'offres. Le nombre de soumissions n'est jamais public : rien n'en est affiché. */
export function TenderCardItem({ tender }: { tender: TenderCard }) {
  const { t } = useTranslation();
  return (
    <li className="flex flex-col gap-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={TENDER_TONE[tender.status]}>{t(`tenders.status.${tender.status}`)}</Pill>
        <span className="text-xs font-semibold text-muted-foreground">{tender.reference}</span>
      </div>
      <h3 className="text-lg font-bold leading-snug">
        <Link to={`/tenders/${tender.id}`} className="hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {tender.title}
        </Link>
      </h3>
      <OrganizationLine organization={tender.organization} />
      <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-muted-foreground">
        {tender.category && (
          <div className="flex items-center gap-1.5">
            <dt className="sr-only">{t("tenders.category")}</dt>
            <Tag className="h-4 w-4" aria-hidden />
            <dd>{tender.category.name}</dd>
          </div>
        )}
        {tender.city && (
          <div className="flex items-center gap-1.5">
            <dt className="sr-only">{t("tenders.city")}</dt>
            <MapPin className="h-4 w-4" aria-hidden />
            <dd>{tender.city.name}</dd>
          </div>
        )}
        <div className="flex items-center gap-1.5">
          <dt className="sr-only">{t("tenders.closesAt")}</dt>
          <CalendarClock className="h-4 w-4" aria-hidden />
          <dd>{t("tenders.closesOn", { date: formatDeadline(tender.closes_at, t("recruitment.at")) })}</dd>
        </div>
      </dl>
    </li>
  );
}

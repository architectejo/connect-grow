import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, CalendarClock, MapPin, Tag } from "lucide-react";
import { ErrorState } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { OrganizationLine } from "@/components/recruitment/OrganizationLine";
import { Pill } from "@/components/recruitment/Pill";
import { BidderSection } from "@/components/tenders/BidderSection";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useTender } from "@/hooks/use-tenders";
import { httpStatus } from "@/lib/errors";
import { TENDER_TONE, formatDeadline } from "@/lib/recruitment";

function Block({ title, text }: { title: string; text: string }) {
  if (!text.trim()) return null;
  return (
    <section className="space-y-1.5">
      <h2 className="text-lg font-bold">{title}</h2>
      <p className="whitespace-pre-line text-sm leading-relaxed text-foreground/90">{text}</p>
    </section>
  );
}

/** Fiche d'un appel d'offres : objet, conditions, date de clôture, dépôt d'une soumission. */
const TenderDetail = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const query = useTender(id);

  let body;
  if (query.isLoading) {
    body = (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-6 w-1/3" />
        <Skeleton className="h-48 w-full rounded-2xl" />
      </div>
    );
  } else if (query.isError || !query.data) {
    body =
      httpStatus(query.error) === 404 ? (
        <ErrorState title={t("tenders.notFoundTitle")} description={t("tenders.notFound")} />
      ) : (
        <ErrorState onRetry={() => query.refetch()} isRetrying={query.isFetching} />
      );
  } else {
    const tender = query.data;
    body = (
      <article className="space-y-8">
        <header className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={TENDER_TONE[tender.status]}>{t(`tenders.status.${tender.status}`)}</Pill>
            <span className="text-sm font-semibold text-muted-foreground">{tender.reference}</span>
          </div>
          <h1 className="text-balance text-2xl font-extrabold md:text-3xl">{tender.title}</h1>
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
          {tender.status === "AWARDED" && tender.awarded_to && <p className="text-sm font-semibold text-primary">{t("tenders.awardedTo", { name: tender.awarded_to })}</p>}
          {tender.status === "CANCELLED" && <p className="text-sm text-muted-foreground">{t("tenders.cancelledNote")}</p>}
        </header>
        <Block title={t("tenders.sections.description")} text={tender.description} />
        <Block title={t("tenders.sections.conditions")} text={tender.conditions} />
        {tender.status !== "CANCELLED" && (
          <div className="rounded-2xl border bg-card p-5 shadow-soft md:p-6">
            <BidderSection tender={tender} />
          </div>
        )}
      </article>
    );
  }

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4">
        <Link to="/tenders">
          <ArrowLeft aria-hidden /> {t("tenders.back")}
        </Link>
      </Button>
      {body}
    </AppShell>
  );
};

export default TenderDetail;

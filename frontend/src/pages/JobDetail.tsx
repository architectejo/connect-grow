import { Link, useLocation, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, CalendarClock, MapPin, Wallet } from "lucide-react";
import { ErrorState, ShareMenu } from "@/components/common";
import { ApplicationCard } from "@/components/jobs/ApplicationCard";
import { ApplyForm } from "@/components/jobs/ApplyForm";
import { ScreeningQuestionsList } from "@/components/jobs/ScreeningQuestionsList";
import { AppShell } from "@/components/layout/AppShell";
import { OrganizationLine } from "@/components/recruitment/OrganizationLine";
import { Pill } from "@/components/recruitment/Pill";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useJobOffer, useMyApplication } from "@/hooks/use-jobs";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { loginPath } from "@/lib/auth-paths";
import { httpStatus } from "@/lib/errors";
import { formatDeadline } from "@/lib/recruitment";
import { serverShareUrl, shareUrl } from "@/lib/share";

function Block({ title, text }: { title: string; text: string }) {
  if (!text.trim()) return null;
  return (
    <section className="space-y-1.5">
      <h2 className="text-lg font-bold">{title}</h2>
      <p className="whitespace-pre-line text-sm leading-relaxed text-foreground/90">{text}</p>
    </section>
  );
}

/** Fiche d'une offre d'emploi et formulaire de candidature (compte connecté). */
const JobDetail = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const location = useLocation();
  const online = useOnlineStatus();
  const { isAuthenticated } = useAuth();
  const offer = useJobOffer(id);
  const mine = useMyApplication(id);

  let body;
  if (offer.isLoading) {
    body = (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-6 w-1/3" />
        <Skeleton className="h-48 w-full rounded-2xl" />
      </div>
    );
  } else if (offer.isError || !offer.data) {
    body =
      httpStatus(offer.error) === 404 ? (
        <ErrorState title={t("jobs.notFoundTitle")} description={t("jobs.notFound")} />
      ) : (
        <ErrorState onRetry={() => offer.refetch()} isRetrying={offer.isFetching} />
      );
  } else {
    const data = offer.data;
    const application = mine.data;
    const active = application && application.status !== "WITHDRAWN" ? application : null;
    let apply;
    if (!isAuthenticated) {
      apply = (
        <Alert>
          <AlertDescription className="flex flex-wrap items-center gap-3">
            {t("jobs.apply.loginRequired")}
            <Button asChild size="sm">
              <Link to={loginPath(location.pathname)}>{t("nav.login")}</Link>
            </Button>
          </AlertDescription>
        </Alert>
      );
    } else if (mine.isLoading) {
      apply = <Skeleton className="h-40 w-full rounded-2xl" />;
    } else if (mine.isError) {
      apply = <ErrorState description={t("jobs.apply.loadError")} onRetry={() => mine.refetch()} isRetrying={mine.isFetching} />;
    } else if (active) {
      apply = (
        <section aria-labelledby="my-application">
          <h2 id="my-application" className="mb-3 text-xl font-bold">
            {t("jobs.apply.alreadyTitle")}
          </h2>
          <ul>
            <ApplicationCard application={active} showOffer={false} online={online} />
          </ul>
        </section>
      );
    } else if (!data.is_open) {
      apply = (
        <Alert>
          <AlertDescription>{t("jobs.apply.closed")}</AlertDescription>
        </Alert>
      );
    } else {
      apply = <ApplyForm offerId={data.id} form={data.application_form} />;
    }

    body = (
      <article className="space-y-8">
        <header className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone="bg-primary/10 text-primary">{data.contract_type_label}</Pill>
            {!data.is_open && <Pill tone="bg-muted text-muted-foreground">{t("jobs.closed")}</Pill>}
          </div>
          <div className="flex items-start justify-between gap-3">
            <h1 className="text-balance text-2xl font-extrabold md:text-3xl">{data.title}</h1>
            <ShareMenu
              url={serverShareUrl("job", data.id, shareUrl(null, `/jobs/${data.id}`))}
              title={data.title}
              text={t("share.text", { title: data.title })}
              label={t("share.jobLabel")}
              className="shrink-0"
            />
          </div>
          <OrganizationLine organization={data.organization} />
          <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-muted-foreground">
            {data.city && (
              <div className="flex items-center gap-1.5">
                <dt className="sr-only">{t("jobs.city")}</dt>
                <MapPin className="h-4 w-4" aria-hidden />
                <dd>{data.city.name}</dd>
              </div>
            )}
            <div className="flex items-center gap-1.5">
              <dt className="sr-only">{t("jobs.deadline")}</dt>
              <CalendarClock className="h-4 w-4" aria-hidden />
              <dd>{t("jobs.deadlineOn", { date: formatDeadline(data.deadline, t("recruitment.at")) })}</dd>
            </div>
            {data.salary_text && (
              <div className="flex items-center gap-1.5">
                <dt className="sr-only">{t("jobs.salary")}</dt>
                <Wallet className="h-4 w-4" aria-hidden />
                <dd>{data.salary_text}</dd>
              </div>
            )}
          </dl>
        </header>
        <Block title={t("jobs.sections.description")} text={data.description} />
        <Block title={t("jobs.sections.essential")} text={data.requirements_essential} />
        <Block title={t("jobs.sections.preferred")} text={data.requirements_preferred} />
        {!!data.screening_questions?.length && (
          <section aria-labelledby="screening-questions" className="space-y-2">
            <h2 id="screening-questions" className="text-lg font-bold">
              {t("jobs.screening.publicTitle")}
            </h2>
            <p className="text-sm text-muted-foreground">{t("jobs.screening.publicHint")}</p>
            <ScreeningQuestionsList questions={data.screening_questions} />
          </section>
        )}
        <div className="rounded-2xl border bg-card p-5 shadow-soft md:p-6">{apply}</div>
      </article>
    );
  }

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4">
        <Link to="/jobs">
          <ArrowLeft aria-hidden /> {t("jobs.back")}
        </Link>
      </Button>
      {body}
    </AppShell>
  );
};

export default JobDetail;

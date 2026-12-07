import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft } from "lucide-react";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { CheckInScanner } from "@/components/events/CheckInScanner";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useEventSummary, useManagedEvent } from "@/hooks/use-events";
import { canOrganize, isEventOnSale } from "@/lib/events";

/** Écran de contrôle des entrées d'un événement (`/events/manage/:id/scan`). */
const EventCheckIn = () => {
  const { t } = useTranslation();
  const { id = "" } = useParams();
  const { active } = useActiveContext();
  const allowed = canOrganize(active, "checkin");
  const { data: event, isLoading, isError, refetch, isFetching } = useManagedEvent(allowed ? id : undefined);
  const { data: summary } = useEventSummary(allowed ? id : undefined);

  return (
    <AccountShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to={`/events/manage/${id}`}>
          <ArrowLeft aria-hidden /> {t("events.scan.back")}
        </Link>
      </Button>
      {!allowed ? (
        <AccessDenied title={t("events.manage.deniedTitle")} description={t("events.scan.denied")} />
      ) : isLoading ? (
        <Skeleton className="h-64 rounded-2xl" />
      ) : isError || !event ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : (
        <div className="mx-auto max-w-xl">
          <PageHeader
            eyebrow={t("events.scan.title")}
            title={event.title}
            description={summary ? t("events.scan.counter", { checked: summary.totals.checked_in, issued: summary.totals.issued }) : undefined}
          />
          {isEventOnSale(event.status) ? (
            <CheckInScanner eventId={event.id} />
          ) : (
            <AccessDenied title={t("events.scan.unavailableTitle")} description={t("events.scan.unavailable")} />
          )}
        </div>
      )}
    </AccountShell>
  );
};

export default EventCheckIn;

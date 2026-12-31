import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Clock, MapPin, ScanLine } from "lucide-react";
import type { MyCheckIn } from "@/api/types";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { EventStatusBadge } from "@/components/events/EventStatusBadge";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useMyCheckIns } from "@/hooks/use-events";
import { useNow } from "@/hooks/use-now";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { canOrganize, checkInWindow, kinshasaDay } from "@/lib/events";
import { formatClockTime, formatDateTime } from "@/lib/format";

function CheckInCard({ row, now }: { row: MyCheckIn; now: number }) {
  const { t } = useTranslation();
  const { event, organizer, check_in_opens_at: opensAt } = row;
  const window_ = checkInWindow(opensAt, event.ends_at, now);
  const sameDay = kinshasaDay(event.starts_at) === kinshasaDay(event.ends_at);

  return (
    <li className="flex flex-col gap-2 rounded-2xl border bg-card p-5 shadow-soft">
      <p className="font-semibold">
        <time dateTime={event.starts_at}>
          {sameDay
            ? `${formatDateTime(event.starts_at)}, ${t("events.until", { time: formatClockTime(event.ends_at) })}`
            : t("events.myCheckIns.range", { start: formatDateTime(event.starts_at), end: formatDateTime(event.ends_at) })}
        </time>
      </p>
      <h2 className="line-clamp-2 font-display text-lg font-bold">{event.title}</h2>
      <p className="flex items-center gap-2 text-sm">
        <MapPin className="h-4 w-4 shrink-0" aria-hidden /> {event.venue_name}
      </p>
      {organizer.display_name && <p className="text-sm text-muted-foreground">{t("events.by", { name: organizer.display_name })}</p>}
      {event.status === "POSTPONED" && (
        <div>
          <EventStatusBadge status={event.status} />
        </div>
      )}
      <p className="flex items-start gap-2 text-sm font-semibold">
        <Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        {window_ === "not_open"
          ? t("events.myCheckIns.opensAt", { date: formatDateTime(opensAt) })
          : window_ === "ended"
            ? t("events.myCheckIns.ended", { date: formatDateTime(event.ends_at) })
            : t("events.myCheckIns.open")}
      </p>
      {/* Toujours actif : l'horloge du téléphone peut être fausse, le serveur tranche */}
      <Button asChild variant={window_ === "open" ? "default" : "outline"} className="mt-auto min-h-12 w-full">
        <Link to={`/events/manage/${event.id}/scan`} state={{ from: "check-ins" }} aria-label={t("events.myCheckIns.openNamed", { title: event.title })}>
          <ScanLine aria-hidden /> {t("events.myCheckIns.action")}
        </Link>
      </Button>
    </li>
  );
}

function CheckInList() {
  const { t } = useTranslation();
  const { active, unavailable } = useActiveContext();
  const online = useOnlineStatus();
  const now = useNow();
  const { data, isPending, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useMyCheckIns();

  if (!data) {
    // Hors ligne, la requête est en pause (ni chargement ni erreur) : surtout ne pas annoncer « aucun contrôle »
    if (isPending && !online) return <ErrorState description={t("events.myCheckIns.offline")} onRetry={() => void refetch()} />;
    if (isPending) {
      return (
        <div className="grid gap-4 md:grid-cols-2">
          <Skeleton className="h-52 rounded-2xl" />
          <Skeleton className="h-52 rounded-2xl" />
        </div>
      );
    }
    return <ErrorState onRetry={() => void refetch()} isRetrying={isFetching} />;
  }

  if (data.length === 0) {
    return (
      <EmptyState
        icon={ScanLine}
        title={t("events.myCheckIns.empty")}
        description={
          <>
            {t("events.myCheckIns.emptyHint")}
            {(unavailable?.length ?? 0) > 0 && <span className="mt-2 block">{t("events.myCheckIns.unavailableHint")}</span>}
          </>
        }
        action={
          <div className="flex flex-col gap-2 sm:flex-row">
            <Button type="button" variant="outline" className="min-h-11" disabled={isFetching} onClick={() => void refetch()}>
              {t("events.myCheckIns.refresh")}
            </Button>
            {canOrganize(active, "checkin") && (
              <Button asChild variant="link" className="min-h-11">
                <Link to="/events/manage">{t("events.manage.title")}</Link>
              </Button>
            )}
          </div>
        }
      />
    );
  }

  const hasScanner = typeof window !== "undefined" && "BarcodeDetector" in window;
  return (
    <div className="space-y-4">
      {!hasScanner && (
        <Alert>
          <AlertDescription>{t("events.myCheckIns.noScanner")}</AlertDescription>
        </Alert>
      )}
      <ul className="grid gap-4 md:grid-cols-2">
        {data.map((row) => (
          <CheckInCard key={row.event.id} row={row} now={now} />
        ))}
      </ul>
      {hasNextPage && (
        <Button type="button" variant="outline" className="min-h-11 w-full" disabled={isFetchingNextPage} onClick={() => void fetchNextPage()}>
          {t("events.loadMore")}
        </Button>
      )}
    </div>
  );
}

/** « Mes contrôles » (`/events/check-ins`) : écran personnel, identique quel que soit le profil actif. */
const MyCheckIns = () => {
  const { t } = useTranslation();
  return (
    <AccountShell>
      <PageHeader eyebrow={t("events.eyebrow")} title={t("events.myCheckIns.title")} description={t("events.myCheckIns.description")} />
      <CheckInList />
    </AccountShell>
  );
};

export default MyCheckIns;

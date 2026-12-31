import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Info, WifiOff } from "lucide-react";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { CheckInScanner } from "@/components/events/CheckInScanner";
import { EventStatusBadge } from "@/components/events/EventStatusBadge";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { eventKeys, useCheckInInfo, useEventSummary } from "@/hooks/use-events";
import { useNow } from "@/hooks/use-now";
import { useOnlineStatus } from "@/hooks/use-online-status";
import type { CheckInInfo } from "@/api/types";
import { apiErrorCode, httpStatus } from "@/lib/errors";
import { checkInWindow, isCheckInAccessLost, isEventOnSale } from "@/lib/events";
import { formatDateTime } from "@/lib/format";

const CHECK_INS_PATH = "/events/check-ins";

function ExitButton({ to, label }: { to: string; label: string }) {
  return (
    <Button asChild variant="outline" className="min-h-12">
      <Link to={to}>{label}</Link>
    </Button>
  );
}

/** Accès retiré pendant le contrôle : le motif exact n'est pas connu de l'écran, il n'en suppose aucun. */
function AccessLost({ ticketRefused }: { ticketRefused: boolean }) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => ref.current?.focus(), []);
  return (
    <div ref={ref} role="alert" tabIndex={-1} className="outline-none">
      <AccessDenied
        title={t("events.scan.lostTitle")}
        description={
          <>
            {t("events.scan.lostText")}
            {ticketRefused && <span className="mt-2 block font-semibold text-foreground">{t("events.scan.lostTicket")}</span>}
          </>
        }
        action={<ExitButton to={CHECK_INS_PATH} label={t("events.scan.backToMine")} />}
      />
    </div>
  );
}

function Refusal({ id, error }: { id: string; error: unknown }) {
  const { t } = useTranslation();
  const mine = <ExitButton to={CHECK_INS_PATH} label={t("events.scan.backToMine")} />;
  // Même texte pour un événement inconnu, étranger, ou sans désignation
  if (httpStatus(error) === 404) return <AccessDenied title={t("events.scan.notFoundTitle")} description={t("events.scan.notFound")} action={mine} />;
  switch (apiErrorCode(error)) {
    case "DENY_PERMISSION":
      return (
        <AccessDenied
          title={t("events.scan.denied")}
          description={t("events.scan.deniedHint")}
          action={<ExitButton to={`/events/manage/${id}`} label={t("events.scan.back")} />}
        />
      );
    case "DENY_OBJECT_STATE":
      return <AccessDenied title={t("events.scan.unavailableTitle")} description={t("events.scan.orgState")} action={mine} />;
    default:
      // Ne dit jamais si c'est le compte ou l'organisation qui est limité
      return <AccessDenied title={t("events.scan.unavailableTitle")} description={t("events.scan.orgSecurity")} action={mine} />;
  }
}

function Gate({ info, fromCheckIns, onAccessLost }: { info: CheckInInfo; fromCheckIns: boolean; onAccessLost: (fromValidation: boolean) => void }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const online = useOnlineStatus();
  const now = useNow();
  const { event } = info;
  // Le bilan n'est demandé qu'à qui peut le lire ; d'une autre organisation, son échec reste silencieux
  const canSummary = active.capabilities.includes("event.view_internal");
  const { data: summary } = useEventSummary(canSummary ? event.id : undefined);

  const exit = fromCheckIns ? (
    <ExitButton to={CHECK_INS_PATH} label={t("events.scan.backToMine")} />
  ) : (
    <ExitButton to={`/events/manage/${event.id}`} label={t("events.scan.back")} />
  );
  if (event.status === "CANCELLED") return <AccessDenied title={t("events.cancelledTitle")} description={t("events.scan.cancelled")} action={exit} />;
  if (!isEventOnSale(event.status)) return <AccessDenied title={t("events.scan.unavailableTitle")} description={t("events.scan.draft")} action={exit} />;

  const window_ = checkInWindow(info.check_in_opens_at, event.ends_at, now);
  const band = !online
    ? t("events.scan.offline")
    : window_ === "not_open"
      ? t("events.scan.notOpen", { date: formatDateTime(info.check_in_opens_at) })
      : window_ === "ended"
        ? t("events.scan.ended", { date: formatDateTime(event.ends_at) })
        : null;

  return (
    <>
      <PageHeader className="mb-4" eyebrow={t("events.scan.title")} title={event.title} description={`${formatDateTime(event.starts_at)} · ${event.venue_name}`} />
      <div className="space-y-4">
        {event.status === "POSTPONED" && <EventStatusBadge status={event.status} />}
        <p className="text-lg font-bold tabular-nums">
          {canSummary && summary
            ? t("events.scan.counter", { checked: summary.totals.checked_in, issued: summary.totals.issued })
            : t("events.scan.checkedIn", { count: info.checked_in })}
        </p>
        {band && (
          <Alert>
            {online ? <Info className="h-4 w-4" aria-hidden /> : <WifiOff className="h-4 w-4" aria-hidden />}
            <AlertDescription>{band}</AlertDescription>
          </Alert>
        )}
        <CheckInScanner eventId={event.id} onAccessLost={onAccessLost} />
      </div>
    </>
  );
}

function CheckInScreen({ id }: { id: string }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const location = useLocation();
  const queryClient = useQueryClient();
  const online = useOnlineStatus();
  const [lost, setLost] = useState<{ ticketRefused: boolean } | null>(null);
  const { data: info, error, isError, isPending, isFetching, refetch } = useCheckInInfo(id, !lost);
  // Le refus l'emporte sur les données gardées en mémoire ; une panne réseau ou 5xx les laisse en place
  const refused = isError && isCheckInAccessLost(error);
  const fromList = (location.state as { from?: string } | null)?.from === "check-ins";
  const fromCheckIns = fromList || !active.capabilities.includes("event.view_internal");

  const lose = useCallback(
    (ticketRefused: boolean) => {
      setLost({ ticketRefused });
      void queryClient.invalidateQueries({ queryKey: eventKeys.myCheckIns });
    },
    [queryClient],
  );

  useEffect(() => {
    if (refused && info && !lost) lose(false);
  }, [refused, info, lost, lose]);

  return (
    <>
      <Button asChild variant="ghost" className="mb-2 -ml-2 min-h-11">
        <Link to={fromCheckIns ? CHECK_INS_PATH : `/events/manage/${id}`}>
          <ArrowLeft aria-hidden /> {t(fromCheckIns ? "events.scan.backToMine" : "events.scan.back")}
        </Link>
      </Button>
      {lost || (refused && info) ? (
        <AccessLost ticketRefused={!!lost?.ticketRefused} />
      ) : refused ? (
        <Refusal id={id} error={error} />
      ) : info ? (
        <Gate info={info} fromCheckIns={fromCheckIns} onAccessLost={lose} />
      ) : isPending && online ? (
        <Skeleton className="h-64 rounded-2xl" />
      ) : (
        <ErrorState onRetry={() => void refetch()} isRetrying={isFetching} />
      )}
    </>
  );
}

/** Écran de contrôle des entrées (`/events/manage/:id/scan`) : il suit la réponse du serveur, pas le profil actif. */
const EventCheckIn = () => {
  const { id = "" } = useParams();
  return (
    <AccountShell hideMobileNav>
      <div className="mx-auto max-w-xl">
        <CheckInScreen key={id} id={id} />
      </div>
    </AccountShell>
  );
};

export default EventCheckIn;

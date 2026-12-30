import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarDays, Loader2, Megaphone, Plus, ScanLine, Trash2 } from "lucide-react";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { EventStatusBadge } from "@/components/events/EventStatusBadge";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useManagedEvents } from "@/hooks/use-events";
import { billingAccess } from "@/lib/billing";
import { canOrganize, isEventOnSale } from "@/lib/events";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const FILTERS = ["", "DRAFT", "PUBLISHED", "POSTPONED", "CANCELLED"] as const;

/** Espace organisateur : événements du profil actif (organisation ou prestataire). */
const EventsManage = () => {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const [status, setStatus] = useState<(typeof FILTERS)[number]>("");
  const allowed = canOrganize(active);
  const canPromote = billingAccess(active).canBuy && canOrganize(active, "edit");
  const { data: events = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useManagedEvents(status, allowed);

  if (!allowed) {
    return (
      <AccountShell>
        <AccessDenied
          title={t("events.manage.deniedTitle")}
          description={t("events.manage.denied")}
          action={
            <Button asChild variant="outline">
              <Link to="/profiles">{t("events.manage.switchProfile")}</Link>
            </Button>
          }
        />
      </AccountShell>
    );
  }

  return (
    <AccountShell>
      <PageHeader
        eyebrow={active.name}
        title={t("events.manage.title")}
        description={t("events.manage.description")}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="outline">
              <Link to="/events/manage/trash">
                <Trash2 aria-hidden /> {t("events.trash.link")}
              </Link>
            </Button>
            {canOrganize(active, "create") && (
              <Button asChild>
                <Link to="/events/manage/new">
                  <Plus aria-hidden /> {t("events.manage.create")}
                </Link>
              </Button>
            )}
          </div>
        }
      />

      <div role="group" aria-label={t("events.manage.filter")} className="mb-6 flex flex-wrap gap-2">
        {FILTERS.map((value) => (
          <button
            key={value || "all"}
            type="button"
            aria-pressed={status === value}
            onClick={() => setStatus(value)}
            className={cn(
              "min-h-9 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              status === value ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
            )}
          >
            {value ? t(`events.status.${value}`) : t("events.manage.all")}
          </button>
        ))}
      </div>

      {isLoading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-24 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : events.length === 0 ? (
        <EmptyState icon={CalendarDays} title={t("events.manage.empty")} description={t("events.manage.emptyHint")} />
      ) : (
        <ul className="space-y-3">
          {events.map((event) => (
            <li key={event.id} className="flex flex-col gap-3 rounded-2xl border bg-card p-4 shadow-soft sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <EventStatusBadge status={event.status} />
                  <h2 className="truncate font-bold">{event.title}</h2>
                </div>
                <p className="text-sm text-muted-foreground">
                  <time dateTime={event.starts_at}>{formatDateTime(event.starts_at)}</time> · {event.venue_name}, {event.city.name}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link to={`/events/manage/${event.id}`}>{t("events.manage.open")}</Link>
                </Button>
                {canPromote && isEventOnSale(event.status) && new Date(event.ends_at).getTime() > Date.now() && (
                  <Button asChild variant="outline" size="sm">
                    <Link to={`/promote/event/${event.id}`} aria-label={t("pay.promote.actionNamed", { title: event.title })}>
                      <Megaphone aria-hidden /> {t("pay.promote.action")}
                    </Link>
                  </Button>
                )}
                {isEventOnSale(event.status) && canOrganize(active, "checkin") && (
                  <Button asChild size="sm">
                    <Link to={`/events/manage/${event.id}/scan`}>
                      <ScanLine aria-hidden /> {t("events.manage.scan")}
                    </Link>
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}

      {hasNextPage && (
        <div className="mt-8 flex justify-center">
          <Button variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
            {isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
            {t("events.loadMore")}
          </Button>
        </div>
      )}
    </AccountShell>
  );
};

export default EventsManage;

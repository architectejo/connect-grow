import { useCallback, useRef } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Loader2, Trash2 } from "lucide-react";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { TrashedEventItem } from "@/components/events/TrashedEventItem";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useTrashedEvents } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { canOrganize } from "@/lib/events";

/** Corbeille des événements du profil actif (`/events/manage/trash`). */
const EventsTrash = () => {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const online = useOnlineStatus();
  const allowed = canOrganize(active);
  const { data, isPending, isError, isFetching, isFetchNextPageError, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useTrashedEvents(allowed);
  const events = data ?? [];
  const titleRef = useRef<HTMLHeadingElement>(null);
  const focusTitle = useCallback(() => titleRef.current?.focus(), []);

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
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to="/events/manage">
          <ArrowLeft aria-hidden /> {t("events.manage.backToList")}
        </Link>
      </Button>
      <PageHeader eyebrow={active.name} title={t("events.trash.title")} description={t("events.trash.description")} titleRef={titleRef} />

      {isPending && !online ? (
        // Hors ligne sans rien en mémoire : la lecture est en pause, la corbeille n'est pas « vide »
        <ErrorState description={t("states.offline")} onRetry={() => refetch()} />
      ) : isPending ? (
        <div className="space-y-3">
          {[0, 1].map((i) => (
            <Skeleton key={i} className="h-28 rounded-2xl" />
          ))}
        </div>
      ) : isError && !data ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : events.length === 0 && !hasNextPage ? (
        <EmptyState icon={Trash2} title={t("events.trash.empty")} description={t("events.trash.emptyHint")} />
      ) : (
        <ul className="space-y-3">
          {events.map((event) => (
            <TrashedEventItem key={event.id} event={event} onGone={focusTitle} />
          ))}
        </ul>
      )}

      {/* Relecture ou « Voir plus » en échec : la liste déjà lue reste affichée */}
      {isError && data && (
        <Alert variant="destructive" role="alert" className="mt-4">
          <AlertDescription className="space-y-3">
            <p>{t("states.errorDescription")}</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="text-foreground"
              onClick={() => (isFetchNextPageError ? fetchNextPage() : refetch())}
              disabled={isFetching || !online}
            >
              {t("states.retry")}
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {hasNextPage && (
        <div className="mt-8 flex flex-col items-center gap-2">
          <Button variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage || !online}>
            {isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
            {t("events.loadMore")}
          </Button>
          {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}
        </div>
      )}
    </AccountShell>
  );
};

export default EventsTrash;

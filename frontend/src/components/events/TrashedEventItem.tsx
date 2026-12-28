import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, RotateCcw, Trash2 } from "lucide-react";
import type { ManagedEvent } from "@/api/types";
import { EventStatusBadge } from "@/components/events/EventStatusBadge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useDeleteEvent, useRestoreEvent } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { canOrganize, describeEventError, hasEnded, isEventOnSale } from "@/lib/events";
import { formatDateTime, formatLongDate } from "@/lib/format";

/**
 * Un événement de la corbeille. Masquage seulement : le serveur reste le juge. `onGone` : la ligne disparaît, le focus
 * qu'elle portait est à replacer.
 */
export function TrashedEventItem({ event, onGone }: { event: ManagedEvent; onGone: () => void }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const online = useOnlineStatus();
  const restore = useRestoreEvent(event.id);
  const destroy = useDeleteEvent(event.id);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const rowRef = useRef<HTMLLIElement>(null);
  const deleteRef = useRef<HTMLButtonElement>(null);

  const manage = canOrganize(active, "delete");
  const onSale = isEventOnSale(event.status);
  const ended = onSale && hasEnded(event);
  // Remettre en ligne est une publication : elle en exige le droit
  const needsPublish = onSale && !canOrganize(active, "create");
  const wasPublished = event.published_at !== null;
  const canRestore = !ended && !needsPublish;
  const restoreEvent = () => {
    const row = rowRef.current;
    // `mutateAsync` : la suite s'exécute même si la ligne est déjà retirée. Le refus est lu dans `restore.error`
    restore.mutateAsync().then(
      () => {
        const focused = document.activeElement;
        if (!focused || focused === document.body || row?.contains(focused)) onGone();
      },
      () => undefined,
    );
  };
  const changeConfirm = (next: boolean) => {
    if (!next && destroy.isPending) return;
    setConfirmDelete(next);
    if (!next) destroy.reset();
  };

  return (
    <li ref={rowRef} className="space-y-3 rounded-2xl border bg-card p-4 shadow-soft">
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <EventStatusBadge status={event.status} />
          <h2 className="min-w-0 break-words font-bold">{event.title}</h2>
        </div>
        <p className="text-sm text-muted-foreground">
          <time dateTime={event.starts_at}>{formatDateTime(event.starts_at)}</time> · {event.venue_name}, {event.city.name}
        </p>
        <p className="text-sm text-muted-foreground">
          {event.deleted_at && t("events.trash.deletedAt", { date: formatLongDate(event.deleted_at) })}{" "}
          {event.purge_at && <span className="font-medium text-foreground">{t("events.trash.purgeAt", { date: formatLongDate(event.purge_at) })}</span>}
        </p>
      </div>

      {ended ? (
        <p className="text-sm text-muted-foreground">{t("events.errors.event_ended")}</p>
      ) : (
        manage && needsPublish && <p className="text-sm text-muted-foreground">{t("events.trash.publishNeeded")}</p>
      )}
      {wasPublished && <p className="text-sm text-muted-foreground">{t("events.errors.event_was_published")}</p>}

      {restore.isError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeEventError(restore.error)}</AlertDescription>
        </Alert>
      )}

      {manage && (
        <div className="flex flex-col gap-2 sm:flex-row">
          {canRestore && (
            <Button
              type="button"
              variant="outline"
              onClick={restoreEvent}
              disabled={restore.isPending || !online}
              aria-label={t("events.trash.restoreNamed", { title: event.title })}
            >
              {restore.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <RotateCcw aria-hidden />}
              {t("events.trash.restore")}
            </Button>
          )}
          {!wasPublished && (
            <Button
              ref={deleteRef}
              type="button"
              variant="ghost"
              className="text-destructive hover:bg-destructive/10 hover:text-destructive"
              onClick={() => setConfirmDelete(true)}
              aria-label={t("events.trash.deleteNamed", { title: event.title })}
            >
              <Trash2 aria-hidden /> {t("events.trash.delete")}
            </Button>
          )}
        </div>
      )}

      {manage && canRestore && !online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <AlertDialog open={confirmDelete} onOpenChange={changeConfirm}>
        <AlertDialogContent
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            if (deleteRef.current) deleteRef.current.focus();
            else onGone(); // événement supprimé : son bouton n'existe plus
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle>{t("events.trash.deleteTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("events.trash.deleteText", { title: event.title })}</AlertDialogDescription>
          </AlertDialogHeader>
          <p role="status" className="text-sm text-muted-foreground">
            {!online && t("common.offlineAction")}
          </p>
          {destroy.isError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{describeEventError(destroy.error)}</AlertDescription>
            </Alert>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={destroy.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              disabled={destroy.isPending || !online}
              onClick={(e) => {
                e.preventDefault();
                destroy.mutate();
              }}
            >
              {destroy.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("events.trash.delete")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </li>
  );
}

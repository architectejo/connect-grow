import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarClock, Loader2, Megaphone, ScanLine, XCircle } from "lucide-react";
import type { ManagedEvent } from "@/api/types";
import { SharePrompt } from "@/components/common/SharePrompt";
import { TrashEventButton } from "@/components/events/TrashEventButton";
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCancelEvent, usePostponeEvent, usePublishEvent } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { CATEGORY_FIELD_ID, canOrganize, describeEventError, hasEnded, isFieldRefused, toApiDateTime, toLocalInput } from "@/lib/events";

/** Mène au champ « Catégorie » du formulaire voisin, au clavier comme au lecteur d'écran. */
function focusCategoryField() {
  const field = document.getElementById(CATEGORY_FIELD_ID);
  field?.scrollIntoView?.({ block: "center" });
  field?.focus({ preventScroll: true });
}

/** Publier, reporter, annuler, contrôler les entrées. Masquage seulement : le serveur reste le juge (403 DENY_PERMISSION). */
export function EventActions({ event }: { event: ManagedEvent }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const online = useOnlineStatus();
  const publish = usePublishEvent(event.id);
  const postpone = usePostponeEvent(event.id);
  const cancel = useCancelEvent(event.id);
  const [postponing, setPostponing] = useState(false);
  const [startsAt, setStartsAt] = useState(toLocalInput(event.starts_at));
  const [endsAt, setEndsAt] = useState(toLocalInput(event.ends_at));
  const [datesInvalid, setDatesInvalid] = useState(false);
  const [message, setMessage] = useState("");
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [proposeShare, setProposeShare] = useState(false);

  // Catégorie enregistrée depuis : le refus de publier ne vaut plus
  const { reset: resetPublish } = publish;
  const categoryId = event.category?.id;
  useEffect(() => resetPublish(), [categoryId, resetPublish]);
  const categoryRequired = isFieldRefused(publish.error, "category_id");

  const live = event.status === "PUBLISHED" || event.status === "POSTPONED";
  const submitPostpone = () => {
    const start = toApiDateTime(startsAt);
    const end = toApiDateTime(endsAt);
    if (!start || !end || endsAt <= startsAt) {
      setDatesInvalid(true);
      return;
    }
    setDatesInvalid(false);
    postpone.mutate({ starts_at: start, ends_at: end }, { onSuccess: () => setPostponing(false) });
  };

  return (
    <section aria-labelledby="actions-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="actions-title" className="font-display text-lg font-bold">
        {t("events.actions.title")}
      </h2>

      <div className="flex flex-wrap gap-2">
        {event.status === "DRAFT" && canOrganize(active, "create") && (
          <Button type="button" onClick={() => publish.mutate(undefined, { onSuccess: () => setProposeShare(true) })} disabled={publish.isPending || !online}>
            {publish.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Megaphone aria-hidden />}
            {t("events.actions.publish")}
          </Button>
        )}
        {live && canOrganize(active, "checkin") && (
          <Button asChild>
            <Link to={`/events/manage/${event.id}/scan`}>
              <ScanLine aria-hidden /> {t("events.manage.scan")}
            </Link>
          </Button>
        )}
        {live && canOrganize(active, "edit") && (
          <Button type="button" variant="outline" onClick={() => setPostponing((v) => !v)} aria-expanded={postponing}>
            <CalendarClock aria-hidden /> {t("events.actions.postpone")}
          </Button>
        )}
        {live && canOrganize(active, "cancel") && (
          <Button type="button" variant="outline" className="text-destructive" onClick={() => setConfirmCancel(true)}>
            <XCircle aria-hidden /> {t("events.actions.cancel")}
          </Button>
        )}
        <TrashEventButton
          event={event}
          onCancelInstead={live && !hasEnded(event) && canOrganize(active, "cancel") ? () => setConfirmCancel(true) : undefined}
        />
        <Button asChild variant="ghost">
          <Link to={`/events/${event.id}`}>{t("events.actions.viewPublic")}</Link>
        </Button>
      </div>
      {event.status === "DRAFT" && <p className="text-xs text-muted-foreground">{t("events.actions.publishHint")}</p>}

      {publish.isError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription className="space-y-3">
            <p>{categoryRequired ? t("events.actions.categoryRequired") : describeEventError(publish.error)}</p>
            {categoryRequired && (
              <Button type="button" variant="outline" size="sm" className="text-foreground" onClick={focusCategoryField}>
                {t("events.actions.chooseCategory")}
              </Button>
            )}
          </AlertDescription>
        </Alert>
      )}

      {postponing && (
        <div className="space-y-4 rounded-xl border bg-muted/30 p-4">
          <p className="text-sm text-muted-foreground">{t("events.actions.postponeHint")}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="postpone-start">{t("events.form.startsAt")}</Label>
              <Input id="postpone-start" type="datetime-local" value={startsAt} onChange={(e) => setStartsAt(e.target.value)} className="h-11" aria-invalid={datesInvalid || undefined} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="postpone-end">{t("events.form.endsAt")}</Label>
              <Input id="postpone-end" type="datetime-local" value={endsAt} onChange={(e) => setEndsAt(e.target.value)} className="h-11" aria-invalid={datesInvalid || undefined} />
            </div>
          </div>
          {datesInvalid && <p role="alert" className="text-sm font-medium text-destructive">{t("events.form.errors.endsBeforeStart")}</p>}
          {postpone.isError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{describeEventError(postpone.error)}</AlertDescription>
            </Alert>
          )}
          <Button type="button" onClick={submitPostpone} disabled={postpone.isPending || !online}>
            {postpone.isPending && <Loader2 className="animate-spin" aria-hidden />}
            {t("events.actions.postponeConfirm")}
          </Button>
        </div>
      )}

      <SharePrompt publication={proposeShare ? { kind: "event", id: event.id, title: event.title } : null} onClose={() => setProposeShare(false)} />

      <AlertDialog open={confirmCancel} onOpenChange={setConfirmCancel}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("events.actions.cancelTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("events.actions.cancelText")}</AlertDialogDescription>
          </AlertDialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="cancel-message">{t("events.actions.cancelMessage")}</Label>
            <Textarea id="cancel-message" value={message} maxLength={500} rows={3} onChange={(e) => setMessage(e.target.value)} />
            <p className="text-xs text-muted-foreground">{t("events.actions.cancelMessageHelp")}</p>
          </div>
          {cancel.isError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{describeEventError(cancel.error, "cancel")}</AlertDescription>
            </Alert>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={cancel.isPending}>{t("events.actions.keep")}</AlertDialogCancel>
            <AlertDialogAction
              disabled={cancel.isPending || !online}
              onClick={(e) => {
                e.preventDefault();
                cancel.mutate(message.trim(), { onSuccess: () => setConfirmCancel(false) });
              }}
            >
              {cancel.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("events.actions.cancelConfirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

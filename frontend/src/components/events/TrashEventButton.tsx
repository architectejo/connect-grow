import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { Loader2, Trash2 } from "lucide-react";
import type { ManagedEvent } from "@/api/types";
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
import { useTrashEvent } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { apiErrorCode } from "@/lib/errors";
import { canOrganize, describeEventError, hasEnded, isEventOnSale } from "@/lib/events";

/**
 * « Mettre à la corbeille », avec confirmation. `onCancelInstead` : fourni seulement si l'annulation est encore possible,
 * proposée quand des commandes interdisent la corbeille.
 */
export function TrashEventButton({ event, onCancelInstead }: { event: ManagedEvent; onCancelInstead?: () => void }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { active } = useActiveContext();
  const online = useOnlineStatus();
  const trash = useTrashEvent(event.id);
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const toCancel = useRef(false);

  if (!canOrganize(active, "delete")) return null;

  const ordered = apiErrorCode(trash.error) === "event_has_orders";
  const onSale = isEventOnSale(event.status);
  const ended = onSale && hasEnded(event);
  // Le restaurer le remettrait en ligne : dire avant qu'il faudra le droit de publier
  const needsPublish = onSale && !ended && !canOrganize(active, "create");
  const changeOpen = (next: boolean) => {
    // Envoi en cours : Échap ne ferme pas, sinon le refus ne s'affiche plus et le retour à la liste ne se fait pas
    if (!next && trash.isPending) return;
    setOpen(next);
    if (!next) trash.reset();
  };

  return (
    <>
      <Button ref={buttonRef} type="button" variant="outline" className="text-destructive" onClick={() => setOpen(true)}>
        <Trash2 aria-hidden /> {t("events.trash.move")}
      </Button>
      <AlertDialog open={open} onOpenChange={changeOpen}>
        <AlertDialogContent
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            // Vers la fenêtre d'annulation, qui a déjà le focus : ne pas le lui reprendre
            if (toCancel.current) toCancel.current = false;
            else buttonRef.current?.focus();
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle>{t("events.trash.moveTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t(ended ? "events.trash.moveTextEnded" : "events.trash.moveText", { title: event.title })}</AlertDialogDescription>
          </AlertDialogHeader>
          {needsPublish && <p className="text-sm font-medium">{t("events.trash.publishNeeded")}</p>}
          <p role="status" className="text-sm text-muted-foreground">
            {!online && t("common.offlineAction")}
          </p>
          {trash.isError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription className="space-y-3">
                <p>{describeEventError(trash.error)}</p>
                {ordered && onCancelInstead && (
                  <>
                    <p>{t("events.trash.cancelInstead")}</p>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="text-foreground"
                      onClick={() => {
                        toCancel.current = true;
                        changeOpen(false);
                        onCancelInstead();
                      }}
                    >
                      {t("events.trash.cancelInsteadAction")}
                    </Button>
                  </>
                )}
              </AlertDescription>
            </Alert>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={trash.isPending}>{t("events.trash.keep")}</AlertDialogCancel>
            <AlertDialogAction
              disabled={trash.isPending || !online || ordered}
              onClick={(e) => {
                e.preventDefault();
                trash.mutate(undefined, { onSuccess: () => navigate("/events/manage") });
              }}
            >
              {trash.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("events.trash.moveConfirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

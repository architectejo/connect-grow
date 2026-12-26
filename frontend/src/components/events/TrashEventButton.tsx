import { useState } from "react";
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

  if (!canOrganize(active, "delete")) return null;

  const ordered = apiErrorCode(trash.error) === "event_has_orders";
  const changeOpen = (next: boolean) => {
    setOpen(next);
    if (!next) trash.reset();
  };

  return (
    <>
      <Button type="button" variant="outline" className="text-destructive" onClick={() => setOpen(true)}>
        <Trash2 aria-hidden /> {t("events.trash.move")}
      </Button>
      <AlertDialog open={open} onOpenChange={changeOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("events.trash.moveTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("events.trash.moveText", { title: event.title })}</AlertDialogDescription>
          </AlertDialogHeader>
          {isEventOnSale(event.status) && hasEnded(event) && <p className="text-sm font-medium">{t("events.trash.moveEnded")}</p>}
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

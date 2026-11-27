import { useId, useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import type { PrimaryAdminNomination, Uuid } from "@/api/types";
import { FormAlert } from "@/components/auth/FormFields";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { useCancelNomination } from "@/hooks/use-primary-admin-nominations";
import { classifyNominationActionError } from "@/lib/nominations";
import { useRateBlock } from "./use-rate-block";

interface CancelNominationDialogProps {
  orgId: Uuid;
  nomination: PrimaryAdminNomination;
  online: boolean;
  onClose: () => void;
  /** La carte disparaît (annulée, déjà close, ou plus annulable). */
  onDone: () => void;
  onAnnounce: (message: string) => void;
}

/** E6j : annuler une nomination ouverte (spec D2 §10.2). Focus initial sur « Garder la nomination » ; aucun rôle ne change. */
export function CancelNominationDialog({ orgId, nomination, online, onClose, onDone, onAnnounce }: CancelNominationDialogProps) {
  const { t } = useTranslation();
  const mutation = useCancelNomination(orgId);
  const [formError, setFormError] = useState<string>();
  const [blocked, block] = useRateBlock();
  const pending = mutation.isPending;
  const offlineId = useId();
  const name = nomination.target.display_name;

  const cancel = async () => {
    if (pending || blocked || !online) return;
    setFormError(undefined);
    try {
      await mutation.mutateAsync(nomination.nomination_id);
      const message = t("nomination.cancel.done");
      toast.success(message);
      onAnnounce(message);
      onDone();
    } catch (error) {
      const failure = classifyNominationActionError(error, "cancel");
      if (failure.kind === "gone") {
        toast.info(failure.message);
        onDone();
      } else if (failure.kind === "denied") {
        toast.error(failure.message);
        onDone();
      } else {
        if (failure.kind === "rate") block(failure.retryAfter);
        setFormError(failure.message);
      }
    }
  };

  return (
    <AlertDialog open onOpenChange={(next) => !next && !pending && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t("nomination.cancel.title", { name })}</AlertDialogTitle>
          <AlertDialogDescription>{t("nomination.cancel.body", { name })}</AlertDialogDescription>
        </AlertDialogHeader>
        <FormAlert message={formError} />
        {!online && (
          <p id={offlineId} className="text-xs text-muted-foreground">
            {t("common.offlineAction")}
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel className="min-h-11" disabled={pending}>
            {t("nomination.cancel.keep")}
          </AlertDialogCancel>
          <Button
            type="button"
            variant="destructive"
            className="min-h-11"
            disabled={pending || blocked || !online}
            aria-describedby={!online ? offlineId : undefined}
            onClick={() => void cancel()}
          >
            {pending && <Loader2 className="animate-spin" aria-hidden />}
            {t("nomination.cancel.submit")}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

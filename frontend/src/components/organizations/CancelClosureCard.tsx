import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { Uuid } from "@/api/types";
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
import { invalidateContexts } from "@/hooks/use-contexts";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useCancelClosure } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode } from "@/lib/api-errors";

/**
 * E23 : annuler une fermeture en cours (`org.archive`, sans mot de passe). Après succès, l'organisation repasse dans `results` à la
 * relecture des profils : la page affiche l'espace normal ; le profil actif n'est pas changé. Le focus initial va sur « Retour ».
 */
export function CancelClosureCard({ org }: { org: { id: Uuid; name: string } }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const queryClient = useQueryClient();
  const mutation = useCancelClosure(org.id);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string>();
  const titleId = useId();

  const confirm = async () => {
    setError(undefined);
    try {
      await mutation.mutateAsync();
      setOpen(false);
      toast.success(t("org.closure.cancelled"));
    } catch (err) {
      setOpen(false);
      const code = getApiErrorCode(err);
      if (code === "closure_not_pending") {
        toast.info(t("org.closure.err.notPending"));
        void invalidateContexts(queryClient);
      } else if (code === "DENY_OBJECT_STATE") {
        setError(t("org.closure.err.alreadyArchived"));
        void invalidateContexts(queryClient);
      } else if (code === "DENY_PERMISSION") {
        setError(t("org.closure.err.permission"));
      } else {
        setError(describeApiError(err, { inOrganization: true }));
      }
    }
  };

  return (
    <section aria-labelledby={titleId} className="rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id={titleId} className="font-display text-lg font-bold">
        {t("org.closure.cancelTitle")}
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">{t("org.closure.cancelBody")}</p>
      {error && (
        <p role="alert" className="mt-3 text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <Button type="button" className="mt-4 min-h-11" disabled={!online || mutation.isPending} aria-describedby={!online ? `${titleId}-offline` : undefined} onClick={() => setOpen(true)}>
        {t("org.closure.cancelTitle")}
      </Button>
      {!online && (
        <p id={`${titleId}-offline`} className="mt-2 text-xs text-muted-foreground">
          {t("common.offlineAction")}
        </p>
      )}

      <AlertDialog open={open} onOpenChange={(next) => !mutation.isPending && setOpen(next)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("org.closure.cancelConfirmTitle", { name: org.name })}</AlertDialogTitle>
            <AlertDialogDescription>{t("org.closure.cancelConfirmBody")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={mutation.isPending} autoFocus>
              {t("org.closure.cancelBack")}
            </AlertDialogCancel>
            <Button type="button" onClick={() => void confirm()} disabled={mutation.isPending}>
              {mutation.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("org.closure.cancelConfirm")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

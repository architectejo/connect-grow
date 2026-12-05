import { useId, useState } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import type { NominationStatus, PrimaryAdminNomination, Uuid } from "@/api/types";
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
import { useAcceptNomination, useDeclineNomination } from "@/hooks/use-primary-admin-nominations";
import { classifyNominationActionError } from "@/lib/nominations";
import { useRateBlock } from "./use-rate-block";

export type NominationResponseMode = "accept" | "decline" | "withdraw";

interface NominationResponseDialogProps {
  mode: NominationResponseMode;
  orgId: Uuid;
  orgName: string;
  nomination: PrimaryAdminNomination;
  online: boolean;
  onClose: () => void;
  /** Réponse prise en compte (ou nomination disparue) ; `status` : issue d'une acceptation (`COMPLETED` ou `PENDING_REVIEW`). */
  onDone: (status?: NominationStatus) => void;
  onAnnounce: (message: string) => void;
}

/**
 * E6i : répondre à une nomination qui me vise (spec D2 §10.1). Accepter (`{confirm: true}`, sans mot de passe), refuser,
 * ou retirer mon acceptation pendant la revue (même route `decline/`, contrat §7.3.3). Focus initial sur l'action sûre
 * (« Pas maintenant », « Garder… »). Aucune relance automatique ; aucun rôle affiché comme changé avant la réponse du serveur.
 */
export function NominationResponseDialog({ mode, orgId, orgName, nomination, online, onClose, onDone, onAnnounce }: NominationResponseDialogProps) {
  const { t } = useTranslation();
  const accept = useAcceptNomination(orgId);
  const decline = useDeclineNomination(orgId);
  const mutation = mode === "accept" ? accept : decline;
  const [formError, setFormError] = useState<string>();
  const [blocked, block] = useRateBlock();
  const pending = mutation.isPending;
  const offlineId = useId();
  const initiator = nomination.initiated_by_display_name || t("nomination.unknownInitiator");

  const run = async () => {
    if (pending || blocked || !online) return;
    setFormError(undefined);
    try {
      let message: string;
      let status: NominationStatus | undefined;
      if (mode === "accept") {
        const result = await accept.mutateAsync(nomination.nomination_id);
        status = result.status;
        // Seule la réponse du serveur dit si le rôle a changé (`COMPLETED`) ou si la revue Connecte+ commence
        message = result.status === "COMPLETED" ? t("nomination.accept.done", { org: orgName }) : t("nomination.accept.review");
      } else {
        await decline.mutateAsync(nomination.nomination_id);
        message = t(mode === "withdraw" ? "nomination.withdraw.done" : "nomination.decline.done");
      }
      toast.success(message);
      onAnnounce(message);
      onDone(status);
    } catch (error) {
      const failure = classifyNominationActionError(error, mode === "accept" ? "accept" : "decline");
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

  const transferNote =
    nomination.kind === "TRANSFER" && nomination.initiator_new_role
      ? t("nomination.transferNote", { initiator, role: t(`role.${nomination.initiator_new_role}`) })
      : null;

  let title: string;
  let keep: string;
  let submit: string;
  let body: JSX.Element;
  if (mode === "accept") {
    title = t("nomination.accept.title", { org: orgName });
    keep = t("nomination.accept.later");
    submit = t("nomination.accept.submit");
    body = (
      <>
        <AlertDialogDescription>{t("nomination.target.duties")}</AlertDialogDescription>
        {transferNote && <p className="text-sm">{transferNote}</p>}
        {nomination.requires_review && <p className="text-sm">{t("nomination.target.reviewNote")}</p>}
      </>
    );
  } else {
    const key = mode === "withdraw" ? "withdraw" : "decline";
    title = t(`nomination.${key}.title`);
    keep = t(`nomination.${key}.keep`);
    submit = t(`nomination.${key}.submit`);
    body = <AlertDialogDescription>{t(`nomination.${key}.body`, { initiator })}</AlertDialogDescription>;
  }

  return (
    <AlertDialog open onOpenChange={(next) => !next && !pending && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          {body}
        </AlertDialogHeader>
        <FormAlert message={formError} />
        {!online && (
          <p id={offlineId} className="text-xs text-muted-foreground">
            {t("common.offlineAction")}
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel className="min-h-11" disabled={pending}>
            {keep}
          </AlertDialogCancel>
          <Button
            type="button"
            variant={mode === "accept" ? "default" : "destructive"}
            className="min-h-11"
            disabled={pending || blocked || !online}
            aria-describedby={!online ? offlineId : undefined}
            onClick={() => void run()}
          >
            {pending && <Loader2 className="animate-spin" aria-hidden />}
            {submit}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

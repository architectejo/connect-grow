import { useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import type { ClosureReasonCode, ClosureResponse, Uuid } from "@/api/types";
import { FormAlert } from "@/components/auth/FormFields";
import { ResponsiveDialog } from "@/components/common/ResponsiveDialog";
import { SensitiveConfirmFields } from "@/components/team/SensitiveConfirmFields";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { invalidateContexts } from "@/hooks/use-contexts";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useOrganizationLimits, useRequestClosure } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode } from "@/lib/api-errors";
import { formatLongDate } from "@/lib/format";
import { isSensitiveConfirmComplete, type SensitiveConfirmValue } from "@/lib/team";
import { cn } from "@/lib/utils";

const CLOSURE_REASONS: readonly ClosureReasonCode[] = ["activity_ended", "duplicate", "merged_into_other", "no_longer_needed", "other"];

interface CloseOrganizationDialogProps {
  org: { id: Uuid; name: string; suspended: boolean };
  onClose: () => void;
}

const EMPTY: SensitiveConfirmValue = { confirmed: false, password: "" };

/**
 * E22 : fermer l'organisation (remplace l'archivage). Effets annoncés, motif codé obligatoire sans présélection, case et ressaisie du
 * mot de passe. Aucun envoi automatique ni mis en file hors ligne ; le mot de passe n'est jamais conservé (vidé après tout échec,
 * mutation à `gcTime: 0`). La date d'effet est donnée par le serveur après l'envoi ; le délai annoncé avant vient de `limits/`.
 */
export function CloseOrganizationDialog({ org, onClose }: CloseOrganizationDialogProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const online = useOnlineStatus();
  const { active, switchToPersonal } = useActiveContext();
  const limits = useOrganizationLimits();
  // Fermeture voulue par l'administrateur principal : retour silencieux au profil personnel, la vue d'état explique (aucune alerte de perte)
  const mutation = useRequestClosure(org.id, () => {
    if (active.type === "ORGANIZATION" && active.id === org.id) switchToPersonal();
  });
  const [reason, setReason] = useState<ClosureReasonCode | "">("");
  const [secret, setSecret] = useState<SensitiveConfirmValue>(EMPTY);
  const [formError, setFormError] = useState<string>();
  const [reasonError, setReasonError] = useState<string>();
  const [passwordError, setPasswordError] = useState<string>();
  const [locked, setLocked] = useState(false);
  const passwordRef = useRef<HTMLInputElement>(null);
  const reasonGroupRef = useRef<HTMLDivElement>(null);
  const pending = mutation.isPending;
  const delay = limits.data?.closure_delay_days;

  const finish = (response: ClosureResponse | null) => {
    onClose();
    void invalidateContexts(queryClient);
    navigate(`/organizations/${org.id}`, { replace: true, state: response ? { closure: response } : undefined });
    window.scrollTo(0, 0); // même adresse, écran entièrement différent : la vue d'état se lit depuis le haut
  };

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    if (pending || locked || !online || !reason || !isSensitiveConfirmComplete(secret)) return;
    setFormError(undefined);
    setReasonError(undefined);
    setPasswordError(undefined);
    try {
      const response = await mutation.mutateAsync({ reason_code: reason, password: secret.password });
      setSecret(EMPTY);
      if (response.lifecycle_status === "CLOSING") {
        toast.success(response.closure_effective_at ? t("org.closure.doneClosing", { date: formatLongDate(response.closure_effective_at) }) : t("org.closure.doneClosingNoDate"));
      } else {
        toast.success(t("org.closure.doneArchived"));
      }
      finish(response);
    } catch (error) {
      // Quel que soit l'échec, le mot de passe quitte le champ ; les autres saisies sont conservées
      mutation.reset();
      setSecret((current) => ({ ...current, password: "" }));
      const code = getApiErrorCode(error);
      const data = (error as { response?: { status?: number; data?: Record<string, unknown> } }).response;
      if (code === "reauthentication_failed") {
        setPasswordError(describeApiError(error, { inOrganization: true }));
        requestAnimationFrame(() => passwordRef.current?.focus());
      } else if (code === "DENY_PERMISSION") {
        setFormError(t("org.closure.err.permission"));
        setLocked(true);
        void invalidateContexts(queryClient);
      } else if (code === "DENY_OBJECT_STATE") {
        setFormError(t("org.closure.err.alreadyArchived"));
        setLocked(true);
        void invalidateContexts(queryClient);
      } else if (code === "closure_already_requested") {
        // Un autre administrateur principal l'a demandée : même issue qu'un succès « en cours »
        toast.info(t("org.closure.err.alreadyRequested"));
        finish(null);
      } else if (data?.status === 400 && Array.isArray(data.data?.reason_code)) {
        setReasonError(t("org.closure.err.reasonRequired"));
        requestAnimationFrame(() => reasonGroupRef.current?.focus());
      } else if (data?.status === 400 && Array.isArray(data.data?.confirm)) {
        setFormError(t("errors.code.confirmation_required"));
      } else {
        setFormError(describeApiError(error, { inOrganization: true }));
      }
    }
  };

  const offlineId = "close-org-offline";
  const submitDisabled = pending || locked || !online || !reason || !isSensitiveConfirmComplete(secret);

  return (
    <ResponsiveDialog open onOpenChange={(next) => !next && !pending && onClose()} title={t("org.closure.title", { name: org.name })} dismissible={!pending}>
      <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
        <section aria-labelledby="close-org-effects" className="space-y-2">
          <h3 id="close-org-effects" className="text-sm font-semibold">
            {t("org.closure.effectsTitle")}
          </h3>
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
            {(["public", "team", "history", "cancel", "restore"] as const).map((key) => (
              <li key={key}>{t(`org.closure.effects.${key}`)}</li>
            ))}
          </ul>
          {typeof delay === "number" && (
            <p className="text-sm">{delay > 0 ? t("org.closure.delayDays", { count: delay }) : t("org.closure.delayImmediate")}</p>
          )}
          {org.suspended && <p className="text-sm">{t("org.closure.suspendedNote")}</p>}
        </section>

        <fieldset className="space-y-2" disabled={pending}>
          <legend id="close-org-reason-label" className="text-sm font-semibold">
            {t("org.closure.reasonLabel")}
          </legend>
          <RadioGroup
            ref={reasonGroupRef}
            value={reason}
            onValueChange={(next) => {
              setReason(next as ClosureReasonCode);
              setReasonError(undefined);
            }}
            aria-labelledby="close-org-reason-label"
            aria-required
            aria-invalid={!!reasonError || undefined}
            aria-describedby={reasonError ? "close-org-reason-error" : undefined}
          >
            {CLOSURE_REASONS.map((code) => {
              const id = `close-org-reason-${code}`;
              return (
                <div key={code} className={cn("rounded-xl border p-3", code === reason && "border-primary bg-primary/5")}>
                  <div className="flex min-h-11 items-center gap-3">
                    <RadioGroupItem id={id} value={code} />
                    <Label htmlFor={id} className="min-h-11 flex-1 cursor-pointer py-3 text-sm font-normal">
                      {t(`org.closure.reason.${code}`)}
                    </Label>
                  </div>
                  {code === "merged_into_other" && <p className="pb-1 pl-7 text-xs text-muted-foreground">{t("org.closure.reason.mergedHint")}</p>}
                </div>
              );
            })}
          </RadioGroup>
          {reasonError && (
            <p id="close-org-reason-error" role="alert" className="text-sm font-medium text-destructive">
              {reasonError}
            </p>
          )}
        </fieldset>

        <SensitiveConfirmFields
          idPrefix="close-org"
          value={secret}
          onChange={(next) => {
            setSecret(next);
            setPasswordError(undefined);
          }}
          confirmLabel={t("org.closure.confirmLabel")}
          error={passwordError}
          disabled={pending || locked}
          passwordRef={passwordRef}
        />

        <FormAlert message={formError} />
        {!online && (
          <p id={offlineId} className="text-xs text-muted-foreground">
            {t("common.offlineAction")}
          </p>
        )}

        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="outline" className="min-h-11" disabled={pending} onClick={onClose} autoFocus>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="destructive" className="min-h-11" disabled={submitDisabled} aria-describedby={!online ? offlineId : undefined}>
            {pending && <Loader2 className="animate-spin" aria-hidden />}
            {t("org.closure.submit")}
          </Button>
        </div>
      </form>
    </ResponsiveDialog>
  );
}

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import type { NominationFallbackRole, NominationKind, OrganizationMember, Uuid } from "@/api/types";
import { FormAlert } from "@/components/auth/FormFields";
import { ResponsiveDialog } from "@/components/common/ResponsiveDialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useCreateNomination } from "@/hooks/use-primary-admin-nominations";
import { FALLBACK_ROLES, classifyCreateNominationError } from "@/lib/nominations";
import { isSensitiveConfirmComplete, type SensitiveConfirmValue } from "@/lib/team";
import { cn } from "@/lib/utils";
import { SensitiveConfirmFields } from "./SensitiveConfirmFields";
import { useRateBlock } from "./use-rate-block";

const EMPTY: SensitiveConfirmValue = { confirmed: false, password: "" };
const KINDS: readonly NominationKind[] = ["PROMOTE", "TRANSFER"];

interface NominatePrimaryAdminDialogProps {
  orgId: Uuid;
  member: OrganizationMember;
  /** Un remplacement (`TRANSFER`) est déjà ouvert dans la liste chargée : « Me remplacer » est désactivé. */
  transferBusy: boolean;
  online: boolean;
  onClose: () => void;
  /** Proposition envoyée : la page place le focus sur le titre « À traiter » (la carte y apparaît). */
  onSent: () => void;
  onAnnounce: (message: string) => void;
}

/**
 * E6f : proposer un membre comme administrateur principal (spec D2 §6, contrat §7.3.1), remplace le transfert direct.
 * Étape 1 : genre (« Ajouter » ou « Me remplacer » avec rôle de repli) et déroulé ; étape 2 : case de confirmation et
 * ressaisie du mot de passe (identifiant caché de `SensitiveConfirmFields` pour le gestionnaire de mots de passe).
 * Aucun rôle ne change à l'envoi. Le mot de passe ne vit que dans l'état du dialogue : vidé après tout échec, au retour à
 * l'étape 1 et au démontage ; jamais dans une URL, un stockage, un toast ni le cache (mutation `gcTime: 0`, `reset()`).
 */
export function NominatePrimaryAdminDialog({ orgId, member, transferBusy, online, onClose, onSent, onAnnounce }: NominatePrimaryAdminDialogProps) {
  const { t } = useTranslation();
  const mutation = useCreateNomination(orgId);
  const [step, setStep] = useState<1 | 2>(1);
  const [kind, setKind] = useState<NominationKind | null>(null);
  const [myRole, setMyRole] = useState<NominationFallbackRole>("ADMIN");
  const [secret, setSecret] = useState<SensitiveConfirmValue>(EMPTY);
  const [formError, setFormError] = useState<string>();
  const [passwordError, setPasswordError] = useState<string>();
  /** 409 nomination_already_open : plus aucun envoi possible avant la fermeture (spec D2 §6.4). */
  const [stuck, setStuck] = useState(false);
  const [blocked, block] = useRateBlock();
  const passwordRef = useRef<HTMLInputElement>(null);
  const pending = mutation.isPending;
  const name = member.display_name;
  const ids = useId();
  const kindLabelId = `${ids}-kind`;
  const myRoleLabelId = `${ids}-my-role`;
  const busyId = `${ids}-busy`;
  const howId = `${ids}-how`;
  const offlineId = `${ids}-offline`;
  const confirmPrefix = "nominate";

  // Étape 2 : focus sur la case de confirmation (spec D2 §17)
  useEffect(() => {
    if (step === 2) requestAnimationFrame(() => document.getElementById(`${confirmPrefix}-confirm`)?.focus());
  }, [step]);

  const effectiveKind = kind === "TRANSFER" && transferBusy ? null : kind;

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    if (pending || blocked || stuck || !online || !effectiveKind) return;
    if (step === 1) {
      setFormError(undefined);
      setStep(2);
      return;
    }
    if (!isSensitiveConfirmComplete(secret)) return;
    setFormError(undefined);
    setPasswordError(undefined);
    try {
      await mutation.mutateAsync({
        membership_id: member.membership_id,
        kind: effectiveKind,
        my_new_role: effectiveKind === "TRANSFER" ? myRole : null,
        confirm: true,
        password: secret.password,
      });
      setSecret(EMPTY);
      mutation.reset();
      const message = t("team.nominate.sent", { name });
      toast.success(message);
      onAnnounce(message);
      onSent();
    } catch (error) {
      // Quel que soit l'échec : le mot de passe quitte le champ et la mutation ; les choix sont conservés
      mutation.reset();
      setSecret((current) => ({ ...current, password: "" }));
      const failure = classifyCreateNominationError(error);
      switch (failure.kind) {
        case "reauth":
          setPasswordError(failure.message);
          requestAnimationFrame(() => passwordRef.current?.focus());
          break;
        case "rate":
          setFormError(failure.message);
          block(failure.retryAfter);
          break;
        case "alreadyOpen":
          setFormError(failure.message);
          setStuck(true);
          break;
        case "gone":
          toast.info(failure.message);
          onClose();
          break;
        case "denied":
          toast.error(failure.message);
          onClose();
          break;
        default:
          setFormError(failure.message);
      }
    }
  };

  const disabled = pending || blocked || stuck || !online;
  const submitDisabled = disabled || !effectiveKind || (step === 2 && !isSensitiveConfirmComplete(secret));

  return (
    <ResponsiveDialog open onOpenChange={(next) => !next && !pending && onClose()} title={t("team.nominate.title", { name })}>
      <form onSubmit={(event) => void submit(event)} className="space-y-4" noValidate>
        {step === 1 ? (
          <>
            <div className="space-y-2">
              <p id={kindLabelId} className="text-sm font-semibold">
                {t("team.nominate.kindLabel")}
              </p>
              <RadioGroup
                value={effectiveKind ?? ""}
                onValueChange={(next) => setKind(next as NominationKind)}
                disabled={pending}
                aria-labelledby={kindLabelId}
              >
                {KINDS.map((option) => {
                  const id = `${ids}-kind-${option}`;
                  const busy = option === "TRANSFER" && transferBusy;
                  const key = option === "PROMOTE" ? "promote" : "transfer";
                  // Le libellé englobe toute la ligne : cible tactile d'au moins 44 px
                  return (
                    <Label
                      key={option}
                      htmlFor={id}
                      className={cn(
                        "flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border p-3 text-sm",
                        option === effectiveKind && "border-primary bg-primary/5",
                        busy && "cursor-not-allowed opacity-60",
                      )}
                    >
                      <RadioGroupItem
                        id={id}
                        value={option}
                        disabled={busy}
                        // Premier affichage : premier choix ; après « Retour » : le choix courant
                        autoFocus={option === (effectiveKind ?? "PROMOTE")}
                        aria-describedby={busy ? busyId : undefined}
                        className="mt-0.5"
                      />
                      <span className="block flex-1 space-y-0.5">
                        <span className="block font-semibold">{t(`team.nominate.${key}`)}</span>
                        <span className="block font-normal text-muted-foreground">{t(`team.nominate.${key}Desc`, { name })}</span>
                        {busy && (
                          <span id={busyId} className="block font-normal text-muted-foreground">
                            {t("team.nominate.transferBusy")}
                          </span>
                        )}
                      </span>
                    </Label>
                  );
                })}
              </RadioGroup>
            </div>

            {effectiveKind === "TRANSFER" && (
              <div className="space-y-2">
                <p id={myRoleLabelId} className="text-sm font-semibold">
                  {t("team.nominate.myRoleLabel")}
                </p>
                <RadioGroup value={myRole} onValueChange={(next) => setMyRole(next as NominationFallbackRole)} disabled={pending} aria-labelledby={myRoleLabelId}>
                  {FALLBACK_ROLES.map((option) => {
                    const id = `${ids}-role-${option}`;
                    return (
                      <Label
                        key={option}
                        htmlFor={id}
                        className={cn("flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border p-3 text-sm", option === myRole && "border-primary bg-primary/5")}
                      >
                        <RadioGroupItem id={id} value={option} className="mt-0.5" />
                        <span className="block flex-1 space-y-0.5">
                          <span className="block font-semibold">{t(`role.${option}`)}</span>
                          <span className="block font-normal text-muted-foreground">{t(`role.${option}_desc`)}</span>
                        </span>
                      </Label>
                    );
                  })}
                </RadioGroup>
              </div>
            )}

            <section aria-labelledby={howId} className="rounded-xl bg-muted/50 p-3">
              <h3 id={howId} className="text-sm font-semibold">
                {t("team.nominate.howTitle")}
              </h3>
              <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm">
                <li>{t("team.nominate.step1", { name })}</li>
                <li>{t("team.nominate.step2")}</li>
                <li>{t("team.nominate.step3")}</li>
                <li>{t("team.nominate.step4")}</li>
              </ol>
            </section>
          </>
        ) : (
          <div className="space-y-4">
            <p className="text-sm">
              {t("team.nominate.summary", { name })}
              {effectiveKind === "TRANSFER" && <> {t("team.nominate.summaryTransfer", { role: t(`role.${myRole}`) })}</>}
            </p>
            <SensitiveConfirmFields
              idPrefix={confirmPrefix}
              value={secret}
              onChange={(next) => {
                setSecret(next);
                setPasswordError(undefined);
              }}
              confirmLabel={t("team.nominate.confirm")}
              error={passwordError}
              disabled={pending || stuck}
              passwordRef={passwordRef}
            />
          </div>
        )}

        <FormAlert message={formError} />
        {!online && (
          <p id={offlineId} className="text-xs text-muted-foreground">
            {t("common.offlineAction")}
          </p>
        )}

        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          {step === 2 ? (
            <Button
              type="button"
              variant="outline"
              className="min-h-11"
              disabled={pending}
              onClick={() => {
                setFormError(undefined);
                setPasswordError(undefined);
                setSecret(EMPTY);
                setStep(1);
              }}
            >
              {t("team.back")}
            </Button>
          ) : (
            <Button type="button" variant="outline" className="min-h-11" disabled={pending} onClick={onClose}>
              {t("common.cancel")}
            </Button>
          )}
          <Button type="submit" className="min-h-11" disabled={submitDisabled} aria-describedby={!online ? offlineId : undefined}>
            {pending && <Loader2 className="animate-spin" aria-hidden />}
            {step === 2 ? t("team.nominate.submit") : t("team.nominate.continue")}
          </Button>
        </div>
      </form>
    </ResponsiveDialog>
  );
}

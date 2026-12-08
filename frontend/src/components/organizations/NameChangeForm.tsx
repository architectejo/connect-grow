import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Info, Loader2 } from "lucide-react";
import type { NameChangeRequest, NameChangeType, OrganizationInternal } from "@/api/types";
import { errorProps, Field, fieldInputClass, FormAlert } from "@/components/auth/FormFields";
import { SensitiveConfirmFields } from "@/components/team/SensitiveConfirmFields";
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
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { invalidateContexts } from "@/hooks/use-contexts";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { organizationKeys, useCreateNameChangeRequest, useOrganizationLimits } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode } from "@/lib/api-errors";
import { FALLBACK_LIMITS } from "@/lib/organization-form";
import {
  buildNameChangeBody,
  classifyNameChangeError,
  initialValues,
  NAME_CHANGE_TYPES,
  NOTE_MAX_LENGTH,
  REASONS_BY_TYPE,
  validateNameChange,
  type NameChangeFieldErrors,
  type NameChangeValues,
} from "@/lib/name-change";
import { isSensitiveConfirmComplete, type SensitiveConfirmValue } from "@/lib/team";
import { cn } from "@/lib/utils";

const SELECT_CLASS =
  "h-12 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";
const EMPTY_SECRET: SensitiveConfirmValue = { confirmed: false, password: "" };

interface NameChangeFormProps {
  org: Pick<OrganizationInternal, "id" | "name" | "legal_name">;
  /** Demande créée (201) : la page affiche son suivi. */
  onCreated: (request: NameChangeRequest) => void;
  /** Conflit avec l'état du serveur : `already_open` (une demande existe déjà), `not_required` (le nom n'est plus verrouillé). */
  onConflict: (kind: "alreadyOpen" | "notRequired") => void;
  /** Retour au profil (« Annuler »). */
  onLeave: () => void;
}

/**
 * E26 : formulaire de demande de modification du nom (spec L1-17 §9.4, §9.5). Type obligatoire sans présélection, champs selon le
 * type, motif, précision, case et ressaisie du mot de passe. Aucun envoi hors ligne ni automatique ; le mot de passe n'est conservé
 * nulle part après un échec. Seuls les champs modifiés sont envoyés.
 */
export function NameChangeForm({ org, onCreated, onConflict, onLeave }: NameChangeFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const queryClient = useQueryClient();
  const { data: limitsData } = useOrganizationLimits();
  const limits = limitsData ?? FALLBACK_LIMITS;
  const create = useCreateNameChangeRequest(org.id);
  const current = { name: org.name, legalName: org.legal_name ?? "" };
  const [values, setValues] = useState<NameChangeValues>(() => initialValues("", current));
  const [secret, setSecret] = useState<SensitiveConfirmValue>(EMPTY_SECRET);
  const [errors, setErrors] = useState<NameChangeFieldErrors>({});
  const [confirmError, setConfirmError] = useState<string>();
  const [passwordError, setPasswordError] = useState<string>();
  const [formError, setFormError] = useState<string>();
  const [notRequired, setNotRequired] = useState(false);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const typeGroupRef = useRef<HTMLDivElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const pending = create.isPending;
  const type = values.type;
  const reasons = type ? REASONS_BY_TYPE[type] : [];
  const dirty = type !== "" || values.note !== "" || secret.password !== "";

  const set = (patch: Partial<NameChangeValues>) => setValues((previous) => ({ ...previous, ...patch }));
  const focusById = (id: string) => requestAnimationFrame(() => document.getElementById(id)?.focus());

  const pickType = (next: NameChangeType) => {
    // Changer de type repart des valeurs de ce type (correction : champs préremplis) ; la précision est conservée
    setValues((previous) => ({ ...initialValues(next, current), note: previous.note }));
    setErrors({});
    setFormError(undefined);
  };

  const showsDisplay = type === "TYPO_CORRECTION" || type === "DISPLAY_NAME_CHANGE";
  const showsLegal = type === "TYPO_CORRECTION" || type === "LEGAL_NAME_CHANGE";
  const firstNameFieldId = showsDisplay ? "nc-display" : "nc-legal";

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    if (pending || !online) return;
    setFormError(undefined);
    setNotRequired(false);
    setPasswordError(undefined);
    setConfirmError(undefined);
    const found = validateNameChange(values, current, limits, t);
    setErrors(found);
    if (found.type) {
      typeGroupRef.current?.focus();
      return;
    }
    if (found.nothing) {
      focusById(firstNameFieldId);
      return;
    }
    if (found.displayName) return focusById("nc-display");
    if (found.legalName) return focusById("nc-legal");
    if (found.reason) return focusById("nc-reason");
    if (found.note) return focusById("nc-note");
    if (!secret.confirmed) {
      setConfirmError(t("nameChange.err.confirmRequired"));
      return focusById("nc-confirm");
    }
    if (!secret.password) {
      setPasswordError(t("nameChange.err.passwordRequired"));
      return focusById("nc-password");
    }
    try {
      const created = await create.mutateAsync(buildNameChangeBody(values, current, secret.password));
      setSecret(EMPTY_SECRET);
      onCreated(created);
    } catch (error) {
      // Quel que soit l'échec, le mot de passe quitte le champ ; les autres saisies sont conservées
      create.reset();
      setSecret((previous) => ({ ...previous, password: "" }));
      const failure = classifyNameChangeError(error);
      switch (failure.kind) {
        case "reauth":
          setPasswordError(describeApiError(error, { inOrganization: true }));
          focusById("nc-password");
          return;
        case "nothing":
          setErrors({ nothing: true });
          focusById(firstNameFieldId);
          return;
        case "notRequired":
          setFormError(t("nameChange.err.notRequired"));
          setNotRequired(true);
          onConflict("notRequired");
          return;
        case "alreadyOpen":
          onConflict("alreadyOpen");
          return;
        case "notOpen":
          setFormError(t("nameChange.err.notOpen"));
          return;
        case "fields": {
          const next: NameChangeFieldErrors = {};
          if (failure.displayName) next.displayName = failure.displayName;
          if (failure.legalName) next.legalName = failure.legalName;
          setErrors(next);
          if (failure.confirm) setConfirmError(t("errors.code.confirmation_required"));
          setFormError(failure.general);
          if (next.displayName) focusById("nc-display");
          else if (next.legalName) focusById("nc-legal");
          return;
        }
        default: {
          const code = getApiErrorCode(error);
          if (code === "DENY_OBJECT_STATE" || code === "DENY_SECURITY") void invalidateContexts(queryClient);
          setFormError(describeApiError(error, { inOrganization: true }));
        }
      }
    }
  };

  const back = () => (dirty ? setLeaveOpen(true) : onLeave());
  const submitDisabled = pending || !online;
  const noteLength = values.note.length;

  return (
    <>
      <Alert className="mb-6 max-w-2xl">
        <Info className="h-4 w-4" aria-hidden />
        <AlertDescription>
          <p className="font-semibold">{t("nameChange.before.title")}</p>
          <ul className="mt-1 list-disc space-y-1 pl-5">
            <li>{t("nameChange.before.publicName")}</li>
            <li>{t("nameChange.before.noInherit")}</li>
            <li>{t("nameChange.before.redo")}</li>
            <li>
              {t("nameChange.before.newEntity")}{" "}
              <Link to="/organizations/new" className="font-semibold underline">
                {t("nameChange.createOrg")}
              </Link>
            </li>
          </ul>
        </AlertDescription>
      </Alert>

      <form onSubmit={(event) => void submit(event)} noValidate className="max-w-2xl space-y-6">
        <section aria-labelledby="nc-current">
          <h2 id="nc-current" className="mb-2 text-sm font-semibold">
            {t("nameChange.currentTitle")}
          </h2>
          <dl className="space-y-1 rounded-xl bg-muted/50 p-4 text-sm">
            <div>
              <dt className="text-muted-foreground">{t("orgEdit.displayNameLabel")}</dt>
              <dd className="font-semibold">{org.name}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">{t("orgEdit.legalNameLabel")}</dt>
              <dd className="font-semibold">{org.legal_name ? org.legal_name : t("nameChange.legalEmpty")}</dd>
            </div>
          </dl>
        </section>

        <fieldset className="space-y-2" disabled={pending}>
          <legend id="nc-type-label" className="text-sm font-semibold">
            {t("nameChange.typeLabel")}
          </legend>
          <RadioGroup
            ref={typeGroupRef}
            value={type}
            onValueChange={(next) => pickType(next as NameChangeType)}
            aria-labelledby="nc-type-label"
            aria-required
            aria-invalid={!!errors.type || undefined}
            aria-describedby={errors.type ? "nc-type-error" : undefined}
          >
            {NAME_CHANGE_TYPES.map((code) => {
              const id = `nc-type-${code}`;
              return (
                <div key={code} className={cn("rounded-xl border p-3", code === type && "border-primary bg-primary/5")}>
                  <div className="flex min-h-11 items-start gap-3">
                    <RadioGroupItem id={id} value={code} className="mt-3.5" aria-describedby={`${id}-desc`} />
                    <Label htmlFor={id} className="min-h-11 flex-1 cursor-pointer py-3 text-sm font-semibold leading-snug">
                      {t(`nameChange.type.${code}`)}
                    </Label>
                  </div>
                  <p id={`${id}-desc`} className="pl-7 text-xs text-muted-foreground">
                    {t(`nameChange.type.${code}_desc`)}
                  </p>
                </div>
              );
            })}
          </RadioGroup>
          {errors.type && (
            <p id="nc-type-error" role="alert" className="text-sm font-medium text-destructive">
              {errors.type}
            </p>
          )}
        </fieldset>

        {type && (
          <>
            {errors.nothing && (
              <p role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/10 p-3 text-sm font-medium text-destructive">
                {t("nameChange.err.nothing")}
              </p>
            )}

            {showsDisplay && (
              <Field
                label={type === "TYPO_CORRECTION" ? t("nameChange.field.displayCorrected") : t("nameChange.field.displayNew")}
                htmlFor="nc-display"
                error={errors.displayName}
              >
                <Input
                  id="nc-display"
                  value={values.displayName}
                  autoComplete="off"
                  disabled={pending}
                  className={fieldInputClass}
                  onChange={(event) => set({ displayName: event.target.value })}
                  {...errorProps("nc-display", errors.displayName)}
                />
              </Field>
            )}

            {showsLegal && (
              <Field
                label={type === "TYPO_CORRECTION" ? t("nameChange.field.legalCorrected") : t("nameChange.field.legalNew")}
                htmlFor="nc-legal"
                error={errors.legalName}
              >
                <Input
                  id="nc-legal"
                  value={values.legalName}
                  autoComplete="off"
                  disabled={pending}
                  className={fieldInputClass}
                  onChange={(event) => set({ legalName: event.target.value })}
                  {...errorProps("nc-legal", errors.legalName)}
                />
              </Field>
            )}

            {type === "LEGAL_NAME_CHANGE" && (
              <div className="flex min-h-11 items-center gap-3">
                <Checkbox id="nc-also" checked={values.alsoDisplay} disabled={pending} onCheckedChange={(checked) => set({ alsoDisplay: checked === true, displayName: checked === true ? values.displayName : "" })} />
                <Label htmlFor="nc-also" className="min-h-11 flex-1 cursor-pointer py-3 text-sm leading-snug">
                  {t("nameChange.field.alsoDisplay")}
                </Label>
              </div>
            )}
            {type === "LEGAL_NAME_CHANGE" && values.alsoDisplay && (
              <Field label={t("nameChange.field.displayNew")} htmlFor="nc-display" error={errors.displayName}>
                <Input
                  id="nc-display"
                  value={values.displayName}
                  autoComplete="off"
                  disabled={pending}
                  className={fieldInputClass}
                  onChange={(event) => set({ displayName: event.target.value })}
                  {...errorProps("nc-display", errors.displayName)}
                />
              </Field>
            )}

            {reasons.length > 1 && (
              <div className="space-y-2">
                <Label htmlFor="nc-reason" className="text-sm font-semibold">
                  {t("nameChange.reasonLabel")}
                </Label>
                <select
                  id="nc-reason"
                  value={values.reason}
                  disabled={pending}
                  className={SELECT_CLASS}
                  onChange={(event) => set({ reason: event.target.value as NameChangeValues["reason"] })}
                  {...errorProps("nc-reason", errors.reason)}
                >
                  <option value="">{t("nameChange.reasonPlaceholder")}</option>
                  {reasons.map((reason) => (
                    <option key={reason} value={reason}>
                      {t(`nameChange.reason.${reason}`)}
                    </option>
                  ))}
                </select>
                {errors.reason && (
                  <p id="nc-reason-error" role="alert" className="text-sm font-medium text-destructive">
                    {errors.reason}
                  </p>
                )}
              </div>
            )}

            <Field
              label={t("nameChange.noteLabel")}
              htmlFor="nc-note"
              error={errors.note}
              hint={t("nameChange.noteHint")}
              aside={
                <span aria-live="off" className="text-xs tabular-nums text-muted-foreground">
                  {t("nameChange.noteCount", { count: noteLength, max: NOTE_MAX_LENGTH })}
                </span>
              }
            >
              <Textarea
                id="nc-note"
                value={values.note}
                disabled={pending}
                className="min-h-[96px] rounded-xl bg-card"
                onChange={(event) => set({ note: event.target.value })}
                {...errorProps("nc-note", errors.note)}
              />
            </Field>
          </>
        )}

        <SensitiveConfirmFields
          idPrefix="nc"
          value={secret}
          onChange={(next) => {
            setSecret(next);
            setPasswordError(undefined);
            setConfirmError(undefined);
          }}
          confirmLabel={t("nameChange.confirmLabel")}
          error={passwordError}
          disabled={pending}
          passwordRef={passwordRef}
        />
        {confirmError && (
          <p role="alert" className="text-sm font-medium text-destructive">
            {confirmError}
          </p>
        )}

        <FormAlert message={formError} />
        {notRequired && (
          <Button asChild variant="link" className="h-auto p-0">
            <Link to={`/organizations/${org.id}/edit`}>{t("nameChange.modifyProfile")}</Link>
          </Button>
        )}
        {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:items-center">
          <Button type="button" variant="ghost" className="min-h-11" onClick={back} disabled={pending}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" size="lg" className="w-full sm:w-auto" disabled={submitDisabled}>
            {pending && <Loader2 className="animate-spin" aria-hidden />}
            {t("nameChange.submit")}
          </Button>
        </div>
      </form>

      <AlertDialog open={leaveOpen} onOpenChange={setLeaveOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("nameChange.leaveTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("nameChange.leaveBody")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("nameChange.leaveStay")}</AlertDialogCancel>
            <AlertDialogAction onClick={onLeave}>{t("nameChange.leaveConfirm")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, Send } from "lucide-react";
import { toast } from "sonner";
import type { JobApplicationForm } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { PdfField } from "@/components/recruitment/PdfField";
import { useApplyToJob } from "@/hooks/use-jobs";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { fieldErrors, recruitmentErrorMessage, validateApplication, type ApplicationDraft } from "@/lib/recruitment";

interface ApplyFormProps {
  offerId: string;
  form: JobApplicationForm;
}

/**
 * Formulaire de candidature : message, CV PDF (type et taille contrôlés ici, contenu contrôlé par le serveur) et
 * consentement obligatoire. Rien n'est mis en file hors ligne ; après un échec, le CV est à re-sélectionner.
 */
export function ApplyForm({ offerId, form }: ApplyFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const apply = useApplyToJob(offerId);
  const [draft, setDraft] = useState<ApplicationDraft>({ message: "", consent: false, cv: null });
  const [submitted, setSubmitted] = useState(false);
  const [serverError, setServerError] = useState<string>();
  const [serverFields, setServerFields] = useState<Record<string, string>>({});

  const local = submitted ? validateApplication(draft, form) : {};
  const errorFor = (key: "cv" | "message" | "consent") => {
    const localKey = local[key];
    return localKey ? t(`jobs.apply.errors.${localKey}`, { max: form.cv_max_mb, length: form.message_max_length }) : serverFields[key];
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    setServerError(undefined);
    setServerFields({});
    if (Object.keys(validateApplication(draft, form)).length > 0 || apply.isPending || !online) return;
    apply.mutate(draft, {
      onSuccess: () => toast.success(t("jobs.apply.sent")),
      onError: (error) => {
        setServerFields(fieldErrors(error));
        setServerError(recruitmentErrorMessage(t, error));
        // Le CV doit être re-sélectionné après un échec (rien n'est conservé pour un nouvel envoi automatique)
        setDraft((d) => ({ ...d, cv: null }));
      },
    });
  };

  const messageError = errorFor("message");
  const consentError = errorFor("consent");

  return (
    <form onSubmit={submit} noValidate className="space-y-5" aria-labelledby="apply-title">
      <h2 id="apply-title" className="text-xl font-bold">
        {t("jobs.apply.title")}
      </h2>

      <div className="space-y-1.5">
        <Label htmlFor="apply-message">{t("jobs.apply.message")}</Label>
        <Textarea
          id="apply-message"
          rows={5}
          value={draft.message}
          maxLength={form.message_max_length + 1}
          disabled={apply.isPending}
          aria-invalid={messageError ? true : undefined}
          aria-describedby={messageError ? "apply-message-error" : undefined}
          onChange={(event) => setDraft((d) => ({ ...d, message: event.target.value }))}
        />
        <p className="text-xs text-muted-foreground">{t("jobs.apply.messageCount", { count: draft.message.length, max: form.message_max_length })}</p>
        {messageError && (
          <p id="apply-message-error" role="alert" className="text-sm font-medium text-destructive">
            {messageError}
          </p>
        )}
      </div>

      <PdfField
        id="apply-cv"
        label={t("jobs.apply.cv")}
        hint={t("jobs.apply.cvHint", { max: form.cv_max_mb })}
        file={draft.cv}
        onChange={(cv) => setDraft((d) => ({ ...d, cv }))}
        error={errorFor("cv")}
        disabled={apply.isPending}
      />

      <div className="space-y-1.5 rounded-xl border bg-secondary/40 p-4">
        <div className="flex items-start gap-3">
          <Checkbox
            id="apply-consent"
            checked={draft.consent}
            disabled={apply.isPending}
            aria-invalid={consentError ? true : undefined}
            aria-describedby={consentError ? "apply-consent-text apply-consent-error" : "apply-consent-text"}
            onCheckedChange={(checked) => setDraft((d) => ({ ...d, consent: checked === true }))}
            className="mt-1"
          />
          <Label htmlFor="apply-consent" id="apply-consent-text" className="text-sm font-normal leading-relaxed">
            {form.consent_text}
          </Label>
        </div>
        <p className="pl-7 text-xs text-muted-foreground">{t("jobs.apply.privacy")}</p>
        {consentError && (
          <p id="apply-consent-error" role="alert" className="pl-7 text-sm font-medium text-destructive">
            {consentError}
          </p>
        )}
      </div>

      {serverError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>
            {serverError}
          </AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <Button type="submit" size="lg" disabled={!online || apply.isPending}>
        {apply.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Send aria-hidden />}
        {apply.isPending ? t("jobs.apply.sending") : t("jobs.apply.submit")}
      </Button>
    </form>
  );
}

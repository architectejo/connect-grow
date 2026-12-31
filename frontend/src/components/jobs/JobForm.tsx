import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { ScreeningQuestionsEditor } from "@/components/jobs/ScreeningQuestionsEditor";
import type { JobOfferBody, ManagedJobOffer } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useJobOfferForm } from "@/hooks/use-jobs";
import { useCities } from "@/hooks/use-marketplace";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { CONTRACT_TYPES, emptyJobDraft, fieldErrors, fieldMessages, jobDraftFrom, jobPayload, recruitmentErrorMessage, validateJobDraft, screeningDraftsFrom, screeningPayload, validateScreening, type JobDraft } from "@/lib/recruitment";
import { apiErrorCode } from "@/lib/errors";

const SELECT_CLASS =
  "h-12 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

interface JobFormProps {
  orgId: string;
  /** Offre à modifier ; absente pour une création. */
  offer?: ManagedJobOffer;
  isPending: boolean;
  error: unknown;
  /** `status` : `PUBLISHED` ou `DRAFT` à la création ; absent en modification (le statut ne change pas). */
  onSubmit: (body: JobOfferBody) => void;
  onCancel: () => void;
}

/** Création et modification d'une offre d'emploi (champs du contrat DEMO-E §1.3). */
export function JobForm({ orgId, offer, isPending, error, onSubmit, onCancel }: JobFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { data: cities = [] } = useCities();
  const [draft, setDraft] = useState<JobDraft>(() => (offer ? jobDraftFrom(offer) : emptyJobDraft()));
  const [submitted, setSubmitted] = useState(false);
  const formSettings = useJobOfferForm(orgId);
  const screening = formSettings.data?.screening;
  const [questions, setQuestions] = useState(() => screeningDraftsFrom(offer?.screening_questions));
  // Première candidature reçue pendant la saisie : le refus du serveur fige les questions pour la suite
  const [lockedByServer, setLockedByServer] = useState(false);
  if (!lockedByServer && apiErrorCode(error) === "screening_questions_locked") setLockedByServer(true);
  const questionsLocked = lockedByServer || !!offer?.questions_locked;
  // Les questions ne partent que si la section est affichée et modifiable : absentes, elles restent inchangées
  const sendQuestions = !!screening?.enabled && !questionsLocked;
  const questionErrors = submitted && sendQuestions ? validateScreening(questions) : {};
  const allowPast = offer?.status === "CLOSED";
  const local = submitted ? validateJobDraft(draft, new Date(), allowPast) : {};
  const server = error ? fieldErrors(error) : {};
  const set = <K extends keyof JobDraft>(key: K, value: JobDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const messageFor = (key: keyof typeof local, serverKey = key as string) =>
    local[key] ? t(`jobs.form.errors.${local[key]}`) : server[serverKey];

  const submit = (status?: "DRAFT" | "PUBLISHED") => (event: FormEvent | { preventDefault: () => void }) => {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateJobDraft(draft, new Date(), allowPast)).length > 0 || isPending || !online) return;
    if (sendQuestions && Object.keys(validateScreening(questions)).length > 0) return;
    onSubmit({ ...jobPayload(draft, status), ...(sendQuestions ? { screening_questions: screeningPayload(questions) } : {}) });
  };

  const field = (id: string, message?: string) => ({
    id: `job-${id}`,
    disabled: isPending,
    "aria-invalid": message ? true : undefined,
    "aria-describedby": message ? `job-${id}-error` : undefined,
  });
  const fieldError = (id: string, message?: string) =>
    message && (
      <p id={`job-${id}-error`} role="alert" className="text-sm font-medium text-destructive">
        {message}
      </p>
    );

  const title = messageFor("title");
  const contract = messageFor("contractType", "contract_type");
  const description = messageFor("description");
  const deadline = messageFor("deadline");
  const salary = messageFor("salaryText", "salary_text");

  return (
    <form onSubmit={submit(offer ? undefined : "PUBLISHED")} noValidate className="space-y-5">
      <div className="space-y-1.5">
        <Label htmlFor="job-title">{t("jobs.form.title")}</Label>
        <Input {...field("title", title)} value={draft.title} maxLength={150} onChange={(e) => set("title", e.target.value)} />
        {fieldError("title", title)}
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="job-contract">{t("jobs.form.contract")}</Label>
          <select {...field("contract", contract)} className={SELECT_CLASS} value={draft.contractType} onChange={(e) => set("contractType", e.target.value as JobDraft["contractType"])}>
            <option value="">{t("jobs.form.choose")}</option>
            {CONTRACT_TYPES.map((type) => (
              <option key={type} value={type}>
                {t(`jobs.contract.${type}`)}
              </option>
            ))}
          </select>
          {fieldError("contract", contract)}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="job-city">{t("jobs.form.city")}</Label>
          <select {...field("city")} className={SELECT_CLASS} value={draft.cityId} onChange={(e) => set("cityId", e.target.value)}>
            <option value="">{t("jobs.form.noCity")}</option>
            {cities.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="job-description">{t("jobs.form.description")}</Label>
        <Textarea {...field("description", description)} rows={6} value={draft.description} onChange={(e) => set("description", e.target.value)} />
        {fieldError("description", description)}
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="job-essential">{t("jobs.form.essential")}</Label>
        <Textarea {...field("essential")} rows={4} value={draft.requirementsEssential} onChange={(e) => set("requirementsEssential", e.target.value)} />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="job-preferred">{t("jobs.form.preferred")}</Label>
        <Textarea {...field("preferred")} rows={3} value={draft.requirementsPreferred} onChange={(e) => set("requirementsPreferred", e.target.value)} />
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="job-deadline">{t("jobs.form.deadline")}</Label>
          <Input {...field("deadline", deadline)} type="datetime-local" value={draft.deadline} onChange={(e) => set("deadline", e.target.value)} />
          <p className="text-xs text-muted-foreground">{t("jobs.form.deadlineHint")}</p>
          {fieldError("deadline", deadline)}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="job-salary">{t("jobs.form.salary")}</Label>
          <Input {...field("salary", salary)} value={draft.salaryText} maxLength={120} onChange={(e) => set("salaryText", e.target.value)} />
          <p className="text-xs text-muted-foreground">{t("jobs.form.salaryHint")}</p>
          {fieldError("salary", salary)}
        </div>
      </div>

      {screening?.enabled ? (
        <ScreeningQuestionsEditor
          questions={questions}
          onChange={setQuestions}
          settings={screening}
          disabled={isPending}
          lockedQuestions={questionsLocked ? (offer?.screening_questions ?? []) : undefined}
          errors={questionErrors}
          serverErrors={error ? fieldMessages(error, "screening_questions") : []}
        />
      ) : screening || !offer?.screening_questions?.length ? null : formSettings.isLoading ? (
        <Skeleton className="h-24 w-full rounded-2xl" />
      ) : (
        <div className="space-y-2 rounded-2xl border bg-card p-4">
          <p className="text-sm text-muted-foreground">{t(online ? "jobs.screening.loadError" : "jobs.screening.offline")}</p>
          {online && (
            <Button type="button" variant="outline" size="sm" disabled={formSettings.isFetching} onClick={() => void formSettings.refetch()}>
              {t("states.retry")}
            </Button>
          )}
        </div>
      )}

      {!!error && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{recruitmentErrorMessage(t, error)}</AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={isPending || !online}>
          {isPending && <Loader2 className="animate-spin" aria-hidden />}
          {offer ? t("jobs.form.save") : t("jobs.form.publish")}
        </Button>
        {!offer && (
          <Button type="button" variant="outline" disabled={isPending || !online} onClick={submit("DRAFT")}>
            {t("jobs.form.saveDraft")}
          </Button>
        )}
        <Button type="button" variant="ghost" disabled={isPending} onClick={onCancel}>
          {t("common.cancel")}
        </Button>
      </div>
    </form>
  );
}

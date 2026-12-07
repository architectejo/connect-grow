import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import type { ManagedTender, TenderBody } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useCategories, useCities } from "@/hooks/use-marketplace";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { emptyTenderDraft, fieldErrors, recruitmentErrorMessage, tenderDraftFrom, tenderPayload, toApiDateTime, validateTenderDraft, type TenderDraft } from "@/lib/recruitment";

const SELECT_CLASS =
  "h-12 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

interface TenderFormProps {
  tender?: ManagedTender;
  isPending: boolean;
  error: unknown;
  onSubmit: (body: TenderBody) => void;
  onCancel: () => void;
}

/**
 * Création et modification d'un appel d'offres. En modification, la date de clôture ne peut qu'être repoussée ; dès
 * qu'une soumission existe, seule la date peut changer. Aucun prix ni commission : l'appel n'en porte pas.
 */
export function TenderForm({ tender, isPending, error, onSubmit, onCancel }: TenderFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { data: cities = [] } = useCities();
  const { data: categories = [] } = useCategories();
  const [draft, setDraft] = useState<TenderDraft>(() => (tender ? tenderDraftFrom(tender) : emptyTenderDraft()));
  const [submitted, setSubmitted] = useState(false);
  const dateOnly = !!tender && tender.submissions_count > 0;
  const local = submitted ? validateTenderDraft(draft) : {};
  const server = error ? fieldErrors(error) : {};
  const set = <K extends keyof TenderDraft>(key: K, value: TenderDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const messageFor = (key: keyof typeof local, serverKey: string = key) => (local[key] ? t(`tenders.form.errors.${local[key]}`) : server[serverKey]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    const errors = validateTenderDraft(draft);
    // En modification restreinte, seuls les champs envoyés sont contrôlés
    const relevant = dateOnly ? { closesAt: errors.closesAt } : tender ? { ...errors, reference: undefined } : errors;
    if (Object.values(relevant).some(Boolean) || isPending || !online) return;
    if (dateOnly) onSubmit({ closes_at: toApiDateTime(draft.closesAt) });
    else {
      const { reference, ...rest } = tenderPayload(draft);
      onSubmit(tender ? rest : { reference, ...rest });
    }
  };

  const field = (id: string, message?: string, disabled = false) => ({
    id: `tender-${id}`,
    disabled: isPending || disabled,
    "aria-invalid": message ? true : undefined,
    "aria-describedby": message ? `tender-${id}-error` : undefined,
  });
  const fieldError = (id: string, message?: string) =>
    message && (
      <p id={`tender-${id}-error`} role="alert" className="text-sm font-medium text-destructive">
        {message}
      </p>
    );

  const reference = messageFor("reference");
  const title = messageFor("title");
  const description = messageFor("description");
  const closesAt = messageFor("closesAt", "closes_at");
  const offline = messageFor("offlineInstructions", "offline_instructions");

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      {dateOnly && <p className="rounded-xl bg-secondary/50 p-3 text-sm">{t("tenders.form.dateOnly")}</p>}
      <div className="grid gap-5 sm:grid-cols-[12rem_1fr]">
        <div className="space-y-1.5">
          <Label htmlFor="tender-reference">{t("tenders.form.reference")}</Label>
          <Input {...field("reference", reference, !!tender)} value={draft.reference} maxLength={50} onChange={(e) => set("reference", e.target.value)} />
          {fieldError("reference", reference)}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="tender-title">{t("tenders.form.title")}</Label>
          <Input {...field("title", title, dateOnly)} value={draft.title} maxLength={150} onChange={(e) => set("title", e.target.value)} />
          {fieldError("title", title)}
        </div>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="tender-description">{t("tenders.form.description")}</Label>
        <Textarea {...field("description", description, dateOnly)} rows={6} value={draft.description} onChange={(e) => set("description", e.target.value)} />
        {fieldError("description", description)}
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="tender-conditions">{t("tenders.form.conditions")}</Label>
        <Textarea {...field("conditions", undefined, dateOnly)} rows={4} value={draft.conditions} onChange={(e) => set("conditions", e.target.value)} />
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="tender-category">{t("tenders.form.category")}</Label>
          <select {...field("category", undefined, dateOnly)} className={SELECT_CLASS} value={draft.categoryId} onChange={(e) => set("categoryId", e.target.value)}>
            <option value="">{t("tenders.form.none")}</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="tender-city">{t("tenders.form.city")}</Label>
          <select {...field("city", undefined, dateOnly)} className={SELECT_CLASS} value={draft.cityId} onChange={(e) => set("cityId", e.target.value)}>
            <option value="">{t("tenders.form.none")}</option>
            {cities.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="tender-closes">{t("tenders.form.closesAt")}</Label>
        <Input {...field("closes", closesAt)} type="datetime-local" value={draft.closesAt} onChange={(e) => set("closesAt", e.target.value)} />
        <p className="text-xs text-muted-foreground">{tender ? t("tenders.form.closesAtEditHint") : t("tenders.form.closesAtHint")}</p>
        {fieldError("closes", closesAt)}
      </div>
      <fieldset className="space-y-2" disabled={isPending || dateOnly}>
        <legend className="text-sm font-medium">{t("tenders.form.modeLabel")}</legend>
        {(["ONLINE", "OFFLINE"] as const).map((mode) => (
          <label key={mode} className="flex items-start gap-2 text-sm">
            <input type="radio" name="tender-mode" className="mt-1" checked={draft.submissionMode === mode} onChange={() => set("submissionMode", mode)} />
            <span>{t(`tenders.form.mode.${mode}`)}</span>
          </label>
        ))}
      </fieldset>
      {draft.submissionMode === "OFFLINE" && (
        <div className="space-y-1.5">
          <Label htmlFor="tender-offline">{t("tenders.form.offline")}</Label>
          <Textarea {...field("offline", offline, dateOnly)} rows={3} value={draft.offlineInstructions} onChange={(e) => set("offlineInstructions", e.target.value)} />
          {fieldError("offline", offline)}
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
          {tender ? t("tenders.form.save") : t("tenders.form.publish")}
        </Button>
        <Button type="button" variant="ghost" disabled={isPending} onClick={onCancel}>
          {t("common.cancel")}
        </Button>
      </div>
    </form>
  );
}

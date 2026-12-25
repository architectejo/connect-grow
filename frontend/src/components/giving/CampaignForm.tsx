import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { HeartHandshake, Loader2 } from "lucide-react";
import type { CampaignFormValues, ManagedCampaign } from "@/api/types";
import { Choices } from "@/components/billing/Choices";
import { PhotoField, type PhotoRemoval } from "@/components/common/PhotoField";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { isFieldRefused, toLocalInput, withoutRefusedField } from "@/lib/events";
import { CURRENCIES, campaignPayload, describeGivingError, isCampaignLocked, validateCampaignDraft, type CampaignDraft } from "@/lib/giving";

interface CampaignFormProps {
  /** Campagne à modifier ; absent pour une création. */
  campaign?: ManagedCampaign;
  isPending: boolean;
  error: unknown;
  /** `onSaved` : à appeler une fois la campagne enregistrée, la photo choisie devient celle de la fiche. */
  onSubmit: (values: Partial<CampaignFormValues>, onSaved: () => void) => void;
  photoRemoval?: PhotoRemoval;
}

/** Création et modification. Après publication : objectif, devise, titre et début figés ; la fin ne peut que reculer. */
export function CampaignForm({ campaign, isPending, error, onSubmit, photoRemoval }: CampaignFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const locked = isCampaignLocked(campaign);
  const [draft, setDraft] = useState<CampaignDraft>({
    title: campaign?.title ?? "",
    description: campaign?.description ?? "",
    fundsUse: campaign?.funds_use ?? "",
    goalAmount: campaign?.goal_amount ?? "",
    currency: campaign?.currency ?? "USD",
    startsAt: toLocalInput(campaign?.starts_at),
    endsAt: toLocalInput(campaign?.ends_at),
    donationsEnabled: campaign?.donations_enabled ?? true,
  });
  const [image, setImage] = useState<File | null>(null);
  const [preparingPhoto, setPreparingPhoto] = useState(false);
  const [seenPhotoError, setSeenPhotoError] = useState<unknown>(null); // refus déjà corrigé par un nouveau choix
  const otherError = withoutRefusedField(error, "image");
  const [submitted, setSubmitted] = useState(false);
  const errors = submitted ? validateCampaignDraft(draft, locked) : {};
  const set = <K extends keyof CampaignDraft>(key: K, value: CampaignDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateCampaignDraft(draft, locked)).length > 0 || isPending || preparingPhoto || !online) return;
    onSubmit(campaignPayload(draft, image, locked), () => setImage(null));
  };

  const field = (id: string, key: keyof typeof errors, disabled = false) => ({
    id: `campaign-${id}`,
    "aria-invalid": errors[key] ? true : undefined,
    "aria-describedby": errors[key] ? `campaign-${id}-error` : undefined,
    disabled: isPending || disabled,
  });
  const fieldError = (id: string, key: keyof typeof errors) =>
    errors[key] && (
      <p id={`campaign-${id}-error`} className="text-sm font-medium text-destructive">
        {t(`campaigns.form.errors.${errors[key]}`)}
      </p>
    );

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <div className="space-y-1.5">
        <Label htmlFor="campaign-title">{t("campaigns.form.title")}</Label>
        <Input {...field("title", "title", locked)} value={draft.title} maxLength={150} onChange={(e) => set("title", e.target.value)} className="h-12" />
        {fieldError("title", "title")}
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="campaign-description">{t("campaigns.form.description")}</Label>
        <Textarea {...field("description", "description")} value={draft.description} rows={6} maxLength={5000} onChange={(e) => set("description", e.target.value)} />
        {fieldError("description", "description")}
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="campaign-fundsUse">{t("campaigns.form.fundsUse")}</Label>
        <Textarea {...field("fundsUse", "fundsUse")} value={draft.fundsUse} rows={3} maxLength={1000} onChange={(e) => set("fundsUse", e.target.value)} />
        {fieldError("fundsUse", "fundsUse")}
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="campaign-goal">{t("campaigns.form.goal")}</Label>
          <Input {...field("goal", "goalAmount", locked)} inputMode="decimal" value={draft.goalAmount} onChange={(e) => set("goalAmount", e.target.value)} className="h-12" />
          {fieldError("goal", "goalAmount")}
        </div>
        <Choices
          legend={t("campaigns.form.currency")}
          value={draft.currency}
          onChange={(value) => set("currency", value as CampaignDraft["currency"])}
          disabled={isPending || locked}
          options={CURRENCIES.map((value) => ({ value, label: t(`giving.currencyOption.${value}`) }))}
        />
      </div>
      {locked && <p className="text-xs text-muted-foreground">{t("campaigns.form.currencyLocked")}</p>}

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="campaign-startsAt">{t("campaigns.form.startsAt")}</Label>
          <Input {...field("startsAt", "startsAt", locked)} type="datetime-local" value={draft.startsAt} onChange={(e) => set("startsAt", e.target.value)} className="h-12" />
          {fieldError("startsAt", "startsAt")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="campaign-endsAt">{t("campaigns.form.endsAt")}</Label>
          <Input {...field("endsAt", "endsAt")} type="datetime-local" value={draft.endsAt} onChange={(e) => set("endsAt", e.target.value)} className="h-12" />
          {fieldError("endsAt", "endsAt")}
        </div>
      </div>
      <p className="text-xs text-muted-foreground">{locked ? t("campaigns.form.endsAtLocked") : t("campaigns.form.timezone")}</p>

      <PhotoField
        id="campaign-image"
        label={t("photoField.label")}
        saved={campaign?.image}
        file={image}
        onFile={(file) => {
          setImage(file);
          setSeenPhotoError(error);
        }}
        onPreparing={setPreparingPhoto}
        removal={photoRemoval}
        invalid={error !== seenPhotoError && isFieldRefused(error, "image")}
        disabled={isPending}
        fallbackIcon={HeartHandshake}
      />

      <div className="space-y-1">
        <label className="flex min-h-11 cursor-pointer items-start gap-3 text-sm">
          <input type="checkbox" checked={draft.donationsEnabled} disabled={isPending} onChange={(e) => set("donationsEnabled", e.target.checked)} className="mt-1 h-4 w-4 accent-primary" aria-describedby="campaign-donations-help" />
          <span className="font-semibold">{t("campaigns.form.donationsEnabled")}</span>
        </label>
        <p id="campaign-donations-help" className="text-xs text-muted-foreground">{t("campaigns.form.donationsEnabledHelp")}</p>
      </div>

      {!!otherError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeGivingError(otherError, draft.currency)}</AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <Button type="submit" className="min-h-12 w-full sm:w-auto" disabled={isPending || preparingPhoto || !online}>
        {isPending && <Loader2 className="animate-spin" aria-hidden />}
        {campaign ? t("campaigns.form.save") : t("campaigns.form.create")}
      </Button>
    </form>
  );
}

import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { CalendarDays, Loader2 } from "lucide-react";
import type { EventFormValues, ManagedEvent } from "@/api/types";
import { PhotoField, type PhotoRemoval } from "@/components/common/PhotoField";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { EventCategoryField } from "@/components/events/EventCategoryField";
import { useEventCategories } from "@/hooks/use-events";
import { useCities } from "@/hooks/use-marketplace";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { CATEGORY_FIELD_ID, categoryOptions, describeEventError, eventPayload, isFieldRefused, toLocalInput, validateEventDraft, withoutRefusedField, type EventDraft } from "@/lib/events";

interface EventFormProps {
  /** Événement à modifier ; absent pour une création. */
  event?: ManagedEvent;
  isPending: boolean;
  error: unknown;
  /** `onSaved` : à appeler une fois l'événement enregistré, la photo choisie devient celle de la fiche. */
  onSubmit: (values: Partial<EventFormValues>, onSaved: () => void) => void;
  photoRemoval?: PhotoRemoval;
}

const SELECT_CLASS =
  "h-12 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

/** Création et modification. Après publication, la ville et les dates sont figées : le report passe par son propre écran. */
export function EventForm({ event, isPending, error, onSubmit, photoRemoval }: EventFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { data: cities = [] } = useCities();
  const locked = !!event && event.status !== "DRAFT";
  const [draft, setDraft] = useState<EventDraft>({
    title: event?.title ?? "",
    description: event?.description ?? "",
    cityId: event?.city.id ?? "",
    communeId: event?.commune?.id ?? "",
    venueName: event?.venue_name ?? "",
    address: event?.address ?? "",
    startsAt: toLocalInput(event?.starts_at),
    endsAt: toLocalInput(event?.ends_at),
    categoryId: event?.category?.id ?? "",
  });
  const [image, setImage] = useState<File | null>(null);
  const [preparingPhoto, setPreparingPhoto] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const errors = submitted ? validateEventDraft(draft, locked) : {};
  const communes = cities.find((c) => c.id === draft.cityId)?.communes ?? [];
  const otherError = withoutRefusedField(withoutRefusedField(error, "category_id"), "image");

  const categories = useEventCategories();
  const options = categoryOptions(categories.data ?? [], event?.category);
  // Une catégorie choisie puis désactivée pendant la saisie n'est plus dans la liste : on revient à celle de l'événement
  const categoryGone = !!draft.categoryId && !options.some((c) => c.id === draft.categoryId);
  const categoryId = categoryGone ? (event?.category?.id ?? "") : draft.categoryId;
  const [categoryReplaced, setCategoryReplaced] = useState(false); // repli signalé, en attente d'un nouvel envoi
  const [seenError, setSeenError] = useState<unknown>(null); // refus déjà corrigé par un nouveau choix
  const categoryRefused = error !== seenError && isFieldRefused(error, "category_id");
  const [seenPhotoError, setSeenPhotoError] = useState<unknown>(null);
  const { refetch: refetchCategories } = categories;
  useEffect(() => {
    if (!categoryRefused) return;
    document.getElementById(CATEGORY_FIELD_ID)?.focus();
    void refetchCategories(); // la liste affichée est périmée
  }, [categoryRefused, refetchCategories]);

  const set = <K extends keyof EventDraft>(key: K, value: EventDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateEventDraft(draft, locked)).length > 0 || isPending || preparingPhoto || !online) return;
    setCategoryReplaced(categoryGone);
    if (categoryGone) {
      // Le champ a changé tout seul : rien ne part avant que l'organisateur l'ait vu. L'envoi suivant vaut accord, même
      // sans nouveau choix (choisir « Aucune » quand elle est déjà affichée ne déclenche aucun `change`).
      set("categoryId", categoryId);
      document.getElementById(CATEGORY_FIELD_ID)?.focus();
      return;
    }
    onSubmit(eventPayload(draft, image, locked), () => setImage(null));
  };

  const field = (id: keyof EventDraft, key: keyof typeof errors) => ({
    id: `event-${id}`,
    "aria-invalid": errors[key] ? true : undefined,
    "aria-describedby": errors[key] ? `event-${id}-error` : undefined,
    disabled: isPending,
  });
  const fieldError = (id: keyof EventDraft, key: keyof typeof errors) =>
    errors[key] && (
      <p id={`event-${id}-error`} className="text-sm font-medium text-destructive">
        {t(`events.form.errors.${errors[key]}`)}
      </p>
    );

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <div className="space-y-1.5">
        <Label htmlFor="event-title">{t("events.form.title")}</Label>
        <Input {...field("title", "title")} value={draft.title} maxLength={150} onChange={(e) => set("title", e.target.value)} className="h-12" />
        {fieldError("title", "title")}
      </div>

      <div className="space-y-1.5">
        <Label htmlFor="event-description">{t("events.form.description")}</Label>
        <Textarea {...field("description", "description")} value={draft.description} rows={6} maxLength={5000} onChange={(e) => set("description", e.target.value)} />
        {fieldError("description", "description")}
      </div>

      <EventCategoryField
        categories={categories}
        options={options}
        value={categoryId}
        current={event?.category}
        published={locked}
        disabled={isPending}
        invalid={categoryRefused || categoryGone || categoryReplaced}
        className={SELECT_CLASS}
        onChange={(id) => {
          set("categoryId", id);
          setCategoryReplaced(false);
          setSeenError(error);
        }}
      />

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="event-cityId">{t("events.form.city")}</Label>
          <select
            {...field("cityId", "cityId")}
            disabled={isPending || locked}
            value={draft.cityId}
            className={SELECT_CLASS}
            onChange={(e) => setDraft((d) => ({ ...d, cityId: e.target.value, communeId: "" }))}
          >
            <option value="">{t("events.form.choose")}</option>
            {cities.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          {fieldError("cityId", "cityId")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="event-communeId">{t("events.form.commune")}</Label>
          <select
            id="event-communeId"
            disabled={isPending || communes.length === 0}
            value={draft.communeId}
            className={SELECT_CLASS}
            onChange={(e) => set("communeId", e.target.value)}
          >
            <option value="">{t("events.form.none")}</option>
            {communes.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="event-venueName">{t("events.form.venue")}</Label>
          <Input {...field("venueName", "venueName")} value={draft.venueName} maxLength={150} onChange={(e) => set("venueName", e.target.value)} className="h-12" />
          {fieldError("venueName", "venueName")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="event-address">{t("events.form.address")}</Label>
          <Input id="event-address" value={draft.address} maxLength={200} disabled={isPending} aria-describedby="event-address-help" onChange={(e) => set("address", e.target.value)} className="h-12" />
          <p id="event-address-help" className="text-xs text-muted-foreground">
            {t("events.form.addressHelp")}
          </p>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="event-startsAt">{t("events.form.startsAt")}</Label>
          <Input {...field("startsAt", "startsAt")} disabled={isPending || locked} type="datetime-local" value={draft.startsAt} onChange={(e) => set("startsAt", e.target.value)} className="h-12" />
          {fieldError("startsAt", "startsAt")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="event-endsAt">{t("events.form.endsAt")}</Label>
          <Input {...field("endsAt", "endsAt")} disabled={isPending || locked} type="datetime-local" value={draft.endsAt} onChange={(e) => set("endsAt", e.target.value)} className="h-12" />
          {fieldError("endsAt", "endsAt")}
        </div>
      </div>
      <p className="text-xs text-muted-foreground">{locked ? t("events.form.datesLocked") : t("events.form.timezone")}</p>

      <PhotoField
        id="event-image"
        label={t("photoField.label")}
        saved={event?.image}
        file={image}
        onFile={(file) => {
          setImage(file);
          setSeenPhotoError(error);
        }}
        onPreparing={setPreparingPhoto}
        removal={photoRemoval}
        invalid={error !== seenPhotoError && isFieldRefused(error, "image")}
        disabled={isPending}
        fallbackIcon={CalendarDays}
      />

      {!!otherError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeEventError(otherError)}</AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      <Button type="submit" className="min-h-12 w-full sm:w-auto" disabled={isPending || preparingPhoto || !online}>
        {isPending && <Loader2 className="animate-spin" aria-hidden />}
        {event ? t("events.form.save") : t("events.form.create")}
      </Button>
    </form>
  );
}

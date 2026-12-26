import { useRef } from "react";
import { useTranslation } from "react-i18next";
import type { EventCategoryRef } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import type { useEventCategories } from "@/hooks/use-events";
import { CATEGORY_FIELD_ID } from "@/lib/events";

interface EventCategoryFieldProps {
  categories: ReturnType<typeof useEventCategories>;
  options: EventCategoryRef[];
  /** Identifiant choisi, ou chaîne vide. */
  value: string;
  onChange: (id: string) => void;
  /** Catégorie enregistrée. Après publication, elle se remplace mais ne se retire plus (contrat S1 §2.3). */
  current?: EventCategoryRef | null;
  published: boolean;
  disabled: boolean;
  /** Choix refusé par le serveur, ou disparu de la liste pendant la saisie. */
  invalid: boolean;
  className: string;
}

/** Catégorie de l'événement. Toujours atteignable au clavier, même sans liste : le message et « Réessayer » sont rattachés au champ. */
export function EventCategoryField({ categories, options, value, onChange, current, published, disabled, invalid, className }: EventCategoryFieldProps) {
  const { t } = useTranslation();
  const select = useRef<HTMLSelectElement>(null);
  const { data, isLoading, isError, isFetching, fetchStatus, refetch } = categories;
  const chosen = data?.find((c) => c.id === value);

  const retry = async () => {
    const result = await refetch();
    if (result.isSuccess) select.current?.focus(); // le bouton disparaît : le focus revient au champ
  };

  const help = () => {
    if (!data && isError) return t("events.form.categoryLoadError");
    if (!data && fetchStatus === "paused") return t("events.form.categoryOffline");
    if (data?.length === 0) return t(published ? "events.form.categoryEmptyPublished" : "events.form.categoryEmpty");
    return chosen?.description || t(published ? "events.form.categoryHelpPublished" : "events.form.categoryHelp");
  };

  return (
    <div className="space-y-1.5">
      <Label htmlFor={CATEGORY_FIELD_ID}>{t("events.form.category")}</Label>
      <select
        ref={select}
        id={CATEGORY_FIELD_ID}
        value={value}
        disabled={disabled}
        aria-busy={isLoading || undefined}
        aria-invalid={invalid || undefined}
        aria-describedby={[invalid && `${CATEGORY_FIELD_ID}-error`, `${CATEGORY_FIELD_ID}-help`].filter(Boolean).join(" ")}
        className={className}
        onChange={(e) => onChange(e.target.value)}
      >
        {(!published || !current) && <option value="">{isLoading ? t("events.form.categoryLoading") : t("events.form.none")}</option>}
        {options.map((c) => (
          <option key={c.id} value={c.id}>
            {data && !data.some((active) => active.id === c.id) ? t("events.form.categoryInactive", { name: c.name }) : c.name}
          </option>
        ))}
      </select>
      {invalid && (
        <p id={`${CATEGORY_FIELD_ID}-error`} className="text-sm font-medium text-destructive">
          {t("events.form.errors.category")}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <p id={`${CATEGORY_FIELD_ID}-help`} aria-live="polite" className="text-xs text-muted-foreground">
          {help()}
        </p>
        {!data && isError && (
          <Button type="button" variant="outline" size="sm" onClick={() => void retry()} disabled={isFetching}>
            {t("states.retry")}
          </Button>
        )}
      </div>
    </div>
  );
}

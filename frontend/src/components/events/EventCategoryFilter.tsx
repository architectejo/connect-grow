import { useRef } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useEventCategories } from "@/hooks/use-events";
import { isCategoryParam } from "@/lib/events";

/** Valeur « toutes » : un slug ne contient jamais d'astérisque. */
const ALL = "*";

interface EventCategoryFilterProps {
  /** Slug (ou identifiant) lu dans l'adresse ; chaîne vide : toutes les catégories. */
  value: string;
  /** Nom lu dans les résultats, pour une catégorie filtrable mais plus proposée. */
  knownName?: string;
  onChange: (slug: string) => void;
}

/** Filtre par catégorie. Masqué si le référentiel est vide et qu'aucun filtre n'est posé. */
export function EventCategoryFilter({ value, knownName, onChange }: EventCategoryFilterProps) {
  const { t } = useTranslation();
  const trigger = useRef<HTMLButtonElement>(null);
  const { data: categories = [], isSuccess, isLoading, isError, isFetching, refetch } = useEventCategories();
  const selected = categories.find((c) => isCategoryParam(c, value));
  if (isSuccess && categories.length === 0 && !value) return null;

  const retry = async () => {
    const result = await refetch();
    if (result.isSuccess) trigger.current?.focus();
  };

  return (
    <div className="space-y-1.5 sm:w-56">
      <Label htmlFor="events-category" className="text-sm font-semibold">
        {t("events.filters.category")}
      </Label>
      <Select value={selected?.slug ?? (value || ALL)} onValueChange={(next) => onChange(next === ALL ? "" : next)}>
        <SelectTrigger ref={trigger} id="events-category" aria-busy={isLoading || undefined} className="h-12 rounded-xl bg-card">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>{t("events.filters.allCategories")}</SelectItem>
          {value && value !== ALL && !selected && <SelectItem value={value}>{knownName ?? t("events.filters.currentCategory")}</SelectItem>}
          {categories.map((c) => (
            <SelectItem key={c.id} value={c.slug}>
              {c.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {isError && !isSuccess && (
        <p className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
          <span role="status">{t("events.filters.categoriesError")}</span>
          <Button type="button" variant="link" size="sm" className="h-auto min-h-9 p-0" onClick={() => void retry()} disabled={isFetching}>
            {t("states.retry")}
          </Button>
        </p>
      )}
    </div>
  );
}

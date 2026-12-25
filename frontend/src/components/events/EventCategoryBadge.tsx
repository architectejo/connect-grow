import { useTranslation } from "react-i18next";
import type { EventCategoryRef } from "@/api/types";
import { Badge } from "@/components/ui/badge";

/** Étiquette de la catégorie ; rien pour un événement sans catégorie (publié avant les catégories, S1 CA-7). */
export function EventCategoryBadge({ category }: { category?: EventCategoryRef | null }) {
  const { t } = useTranslation();
  if (!category) return null;
  return (
    <Badge variant="outline" className="max-w-full">
      <span className="sr-only">{t("events.categoryLabel")} </span>
      <span className="truncate" title={category.name}>
        {category.name}
      </span>
    </Badge>
  );
}

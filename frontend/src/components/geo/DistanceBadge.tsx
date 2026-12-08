import { Navigation } from "lucide-react";
import { useTranslation } from "react-i18next";
import { formatDistanceKm } from "@/lib/geo";
import { cn } from "@/lib/utils";

/** « à 2,5 km » : affiché seulement quand le serveur renvoie `distance_km` (recherche « près de moi »). */
export function DistanceBadge({ km, className }: { km?: number | null; className?: string }) {
  const { t } = useTranslation();
  if (typeof km !== "number") return null;
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary", className)}>
      <Navigation className="h-3 w-3" aria-hidden />
      {t("geo.distanceBadge", { distance: formatDistanceKm(km) })}
    </span>
  );
}

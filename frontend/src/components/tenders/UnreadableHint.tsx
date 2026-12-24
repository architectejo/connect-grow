import { useTranslation } from "react-i18next";
import { FileWarning } from "lucide-react";

/**
 * Aide affichée à la place de la note d'une soumission illisible (ECA-02). Texte en clair, lisible par les lecteurs
 * d'écran (l'icône est décorative) ; aucune cause technique. `id` : cible de `aria-describedby` du bouton désactivé.
 */
export function UnreadableHint({ id }: { id?: string }) {
  const { t } = useTranslation();
  return (
    <p id={id} className="flex items-start gap-2 rounded-xl border border-warning/40 bg-warning/10 p-3 text-sm">
      <FileWarning className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
      <span>{t("tenders.unreadable.hint")}</span>
    </p>
  );
}

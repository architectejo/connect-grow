import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Ban } from "lucide-react";
import type { TargetedMeasure, Uuid } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface RestrictionBannerProps {
  organizationId: Uuid;
  /** Mesures ciblées déjà triées (`organizationStates`). Vide : aucune bannière. */
  measures: TargetedMeasure[];
  /** `org.view_restrictions` : le lien mène au détail ; sinon un texte explique qui peut le lire. */
  canViewDetail: boolean;
  className?: string;
}

/**
 * E20 : « restriction en cours ». Dit CE QUI est bloqué (tous les rôles), jamais pourquoi (réservé à l'écran « Restrictions »).
 * Aucun rôle vivant (la bannière persiste, elle n'est pas annoncée) ; texte en `text-foreground`, statut = icône + mot (spec §13).
 */
export function RestrictionBanner({ organizationId, measures, canViewDetail, className }: RestrictionBannerProps) {
  const { t } = useTranslation();
  if (measures.length === 0) return null;
  return (
    <Alert role={undefined} data-testid="restriction-banner" className={cn("border-warning/60 bg-background text-foreground", className)}>
      <Ban className="h-4 w-4" aria-hidden />
      <p className="mb-1 text-base font-semibold leading-tight">{t("restriction.banner.title")}</p>
      <AlertDescription className="space-y-2 text-foreground">
        {measures.length === 1 ? (
          <p>{t(`restriction.measure.${measures[0]}.effect`)}</p>
        ) : (
          <ul className="list-disc space-y-1 pl-5">
            {measures.map((measure) => (
              <li key={measure}>{t(`restriction.measure.${measure}.label`)}</li>
            ))}
          </ul>
        )}
        {canViewDetail ? (
          <Button asChild variant="link" className="h-auto min-h-11 p-0">
            <Link to={`/organizations/${organizationId}/restrictions`}>{t("restriction.banner.detail")}</Link>
          </Button>
        ) : (
          <p className="text-sm text-muted-foreground">{t("restrictions.reduced.who")}</p>
        )}
      </AlertDescription>
    </Alert>
  );
}

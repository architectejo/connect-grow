import { forwardRef } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Ban } from "lucide-react";
import type { Uuid } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { restrictionTextKey } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

interface RestrictionNoticeProps {
  /** Clé `measure` d'un refus `DENY_RESTRICTION` (`restrictionMeasure(error)`), ou null : texte générique. */
  measure: string | null;
  organizationId: Uuid;
  /** `org.view_restrictions` : lien vers le détail ; sinon un texte renvoie aux administrateurs. */
  canViewDetail: boolean;
  className?: string;
}

/**
 * Refus d'une action par une restriction ciblée (spec L1-17 §6.2), pour un membre. Ce n'est pas une erreur de saisie : bordure
 * d'avertissement, jamais `destructive`. `role="alert"` (réponse à une action) ; focalisable pour recevoir le focus après le refus.
 * Jamais affiché à un acheteur ni à un tiers : ils reçoivent le texte neutre de `seller_contact_unavailable`.
 */
export const RestrictionNotice = forwardRef<HTMLDivElement, RestrictionNoticeProps>(function RestrictionNotice(
  { measure, organizationId, canViewDetail, className },
  ref,
) {
  const { t } = useTranslation();
  return (
    <Alert ref={ref} role="alert" tabIndex={-1} className={cn("border-warning/60 bg-background text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring", className)}>
      <Ban className="h-4 w-4" aria-hidden />
      <AlertDescription className="space-y-1 text-foreground">
        <p>{t(restrictionTextKey(measure))}</p>
        {canViewDetail ? (
          <Button asChild variant="link" className="h-auto min-h-11 p-0">
            <Link to={`/organizations/${organizationId}/restrictions`}>{t("errors.restriction.seeDetail")}</Link>
          </Button>
        ) : (
          <p className="text-sm text-muted-foreground">{t("errors.restriction.askAdmin")}</p>
        )}
      </AlertDescription>
    </Alert>
  );
});

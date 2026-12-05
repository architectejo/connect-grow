import { Clock, ShieldAlert } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { OrganizationGovernance } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

/**
 * E18 : bannière de gouvernance (spec D2 §3), rendue une seule fois par `OrganizationPage`, au-dessus des sections.
 * Ordre (L1-17 §5.1) : « administration à régulariser » (`MISSING`), puis « en cours d'examen » (`under_review`) ; les deux se cumulent.
 * Aucun lien d'aide ni bouton « me promouvoir » : aucune promotion automatique (ADR 0010 Q17), la régularisation ne relève pas de cet écran.
 * Aucun rôle vivant (pas de seconde région `aria-live` à chaque section) ; aucun texte ne dit pourquoi ni ne cite de seuil.
 * Tout vient de `governance` (jamais d'état codé en dur) ; absent (serveur antérieur à B8) : rien n'est rendu.
 */
export function GovernanceBanner({ governance, className }: { governance?: OrganizationGovernance; className?: string }) {
  const { t } = useTranslation();
  const missing = governance?.primary_admin_state === "MISSING";
  const review = governance?.under_review === true;
  if (!missing && !review) return null;
  return (
    <div className={cn("mb-6 space-y-3", className)}>
      {/* `role={undefined}` retire le `role="alert"` de shadcn : la bannière persiste, elle n'est pas annoncée */}
      {missing && (
        <Alert role={undefined} data-testid="governance-missing" className="border-warning/50 text-foreground">
          <ShieldAlert className="h-4 w-4" aria-hidden />
          {/* Texte en gras, pas un titre : la bannière précède le h1 de la section (ordre de la spec §4.2) */}
          <p className="mb-1 text-base font-semibold leading-tight">{t("governance.missing.title")}</p>
          <AlertDescription>
            <p>{t("governance.missing.body")}</p>
          </AlertDescription>
        </Alert>
      )}
      {review && (
        <Alert role={undefined} data-testid="governance-review" className="text-foreground">
          <Clock className="h-4 w-4" aria-hidden />
          <p className="mb-1 text-base font-semibold leading-tight">{t("governance.review.title")}</p>
          <AlertDescription>
            <p>{t("governance.review.body")}</p>
          </AlertDescription>
        </Alert>
      )}
    </div>
  );
}

/** Badges d'état de gouvernance d'une carte de `/profiles` (spec D2 §3.4), dans le même ordre que les bannières. */
export function GovernanceBadges({ governance }: { governance?: OrganizationGovernance }) {
  const { t } = useTranslation();
  const missing = governance?.primary_admin_state === "MISSING";
  const review = governance?.under_review === true;
  if (!missing && !review) return null;
  return (
    <>
      {missing && (
        <Badge variant="outline" className="gap-1">
          <ShieldAlert className="h-3 w-3" aria-hidden />
          {t("governance.missing.badge")}
        </Badge>
      )}
      {review && (
        <Badge variant="outline" className="gap-1">
          <Clock className="h-3 w-3" aria-hidden />
          {t("governance.review.badge")}
        </Badge>
      )}
    </>
  );
}

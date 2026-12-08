import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Loader2, Moon } from "lucide-react";
import type { OrganizationInternal } from "@/api/types";
import { RestrictionNotice } from "@/components/common/RestrictionNotice";
import { useOrganizationAnnouncer } from "@/components/organizations/organization-announcer";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { invalidateContexts } from "@/hooks/use-contexts";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { organizationKeys, useResumeOrganization } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode, isRestrictionDenial, restrictionMeasure } from "@/lib/api-errors";

/**
 * E20 / E24 : organisation considérée comme inactive. La reprise est un seul geste (le libellé du bouton vaut consentement : action
 * réversible, sans effet sur les tiers). Le bouton dépend de `org.confirm_activity` (jamais bloquée par une restriction ciblée).
 * La bannière n'a aucun rôle vivant ; le résultat est annoncé par la région unique de la page.
 */
export function DormantBanner({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const queryClient = useQueryClient();
  const { announce } = useOrganizationAnnouncer();
  const resume = useResumeOrganization(org.id);
  const [error, setError] = useState<string>();
  const [measure, setMeasure] = useState<string | null>(null);
  const canConfirm = org.capabilities.includes("org.confirm_activity");

  const confirm = async () => {
    setError(undefined);
    setMeasure(null);
    try {
      await resume.mutateAsync();
      announce(t("org.dormant.done"));
    } catch (err) {
      const code = getApiErrorCode(err);
      if (code === "organization_not_dormant") {
        // Déjà réactivée (cron ou autre membre) : même issue qu'un succès
        await Promise.all([queryClient.invalidateQueries({ queryKey: organizationKeys.internal(org.id) }), invalidateContexts(queryClient)]);
        announce(t("org.dormant.done"));
      } else if (isRestrictionDenial(err)) {
        setMeasure(restrictionMeasure(err) ?? "generic");
        void invalidateContexts(queryClient);
      } else {
        setError(describeApiError(err, { inOrganization: true }));
      }
    }
  };

  return (
    <Alert role={undefined} data-testid="dormant-banner" className="border-border bg-background text-foreground">
      <Moon className="h-4 w-4" aria-hidden />
      <p className="mb-1 text-base font-semibold leading-tight">{t("org.dormant.title")}</p>
      <AlertDescription className="space-y-3 text-foreground">
        <p>{t("org.dormant.body")}</p>
        {canConfirm ? (
          <div className="space-y-2">
            <Button type="button" className="min-h-11 w-full sm:w-auto" disabled={!online || resume.isPending} aria-describedby={!online ? "dormant-offline" : undefined} onClick={() => void confirm()}>
              {resume.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("org.dormant.confirm")}
            </Button>
            {!online && (
              <p id="dormant-offline" className="text-xs text-muted-foreground">
                {t("common.offlineAction")}
              </p>
            )}
            {measure && <RestrictionNotice measure={measure === "generic" ? null : measure} organizationId={org.id} canViewDetail={org.capabilities.includes("org.view_restrictions")} />}
            {error && (
              <p role="alert" className="text-sm font-medium text-destructive">
                {error}
              </p>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">{t("org.dormant.askAdmin")}</p>
        )}
      </AlertDescription>
    </Alert>
  );
}

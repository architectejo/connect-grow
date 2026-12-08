import { lazy, Suspense, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { DoorClosed } from "lucide-react";
import type { Uuid } from "@/api/types";
import { Button } from "@/components/ui/button";
import { useOnlineStatus } from "@/hooks/use-online-status";

// Fenêtre chargée à l'ouverture seulement (réseau faible)
const CloseOrganizationDialog = lazy(() => import("@/components/organizations/CloseOrganizationDialog").then((m) => ({ default: m.CloseOrganizationDialog })));

interface CloseOrganizationCardProps {
  org: { id: Uuid; name: string; capabilities: string[]; suspended?: boolean };
}

/**
 * E22 : carte « Fermer l'organisation », réservée aux détenteurs de `org.archive` (administrateur principal). Remplace l'archivage.
 * Le serveur reste le juge : la carte n'apparaît que si la capacité figure dans la liste reçue.
 */
export function CloseOrganizationCard({ org }: CloseOrganizationCardProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const [open, setOpen] = useState(false);
  const titleId = useId();
  if (!org.capabilities.includes("org.archive")) return null;
  return (
    <section aria-labelledby={titleId} className="rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id={titleId} className="font-display text-lg font-bold">
        {t("org.closure.cardTitle")}
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">{t("org.closure.cardBody")}</p>
      <Button
        type="button"
        variant="outline"
        className="mt-4 min-h-11 border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive"
        disabled={!online}
        aria-describedby={!online ? `${titleId}-offline` : undefined}
        onClick={() => setOpen(true)}
      >
        <DoorClosed aria-hidden /> {t("org.closure.open")}
      </Button>
      {!online && (
        <p id={`${titleId}-offline`} className="mt-2 text-xs text-muted-foreground">
          {t("common.offlineAction")}
        </p>
      )}
      {open && (
        <Suspense fallback={null}>
          <CloseOrganizationDialog org={{ id: org.id, name: org.name, suspended: org.suspended === true }} onClose={() => setOpen(false)} />
        </Suspense>
      )}
    </section>
  );
}

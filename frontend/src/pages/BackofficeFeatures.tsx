import { useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import type { FeatureSwitch } from "@/api/types";
import { BackofficeNav } from "@/components/backoffice/BackofficeNav";
import { AccessDenied, ErrorState, OfflineBanner, PageHeader } from "@/components/common";
import { AccountShell } from "@/components/layout/AccountShell";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useFeatureSwitches, useToggleFeature } from "@/hooks/use-backoffice";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { STEP_UP_CANCELLED, useStepUp } from "@/hooks/use-step-up";
import { describeApiError } from "@/lib/api-errors";
import { httpStatus } from "@/lib/errors";

/** Interrupteurs de fonctionnalités (L1-15) : le serveur décide du droit ; aucune règle d'accès codée ici. */
const BackofficeFeatures = () => {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const list = useFeatureSwitches();
  const toggle = useToggleFeature();
  const { run, dialog } = useStepUp();
  const [target, setTarget] = useState<FeatureSwitch | null>(null);
  const [last, setLast] = useState<{ label: string; enabled: boolean; at: Date } | null>(null);

  const apply = async () => {
    if (!target) return;
    const next = !target.enabled;
    const current = target;
    setTarget(null);
    try {
      await run(() => toggle.mutateAsync({ key: current.key, enabled: next }));
      setLast({ label: current.label, enabled: next, at: new Date() });
      toast.success(t(next ? "backoffice.features.enabledDone" : "backoffice.features.disabledDone", { name: current.label }));
    } catch (error) {
      if (error !== STEP_UP_CANCELLED) toast.error(describeApiError(error));
    }
  };

  return (
    <AccountShell className="space-y-6">
      <OfflineBanner />
      <PageHeader title={t("backoffice.features.title")} description={t("backoffice.features.description")} />
      <BackofficeNav />
      {list.isLoading ? (
        <Skeleton className="h-48 rounded-2xl" aria-busy="true" />
      ) : httpStatus(list.error) === 403 || httpStatus(list.error) === 401 ? (
        <AccessDenied description={t("backoffice.denied")} />
      ) : list.isError ? (
        <ErrorState description={describeApiError(list.error)} onRetry={() => list.refetch()} isRetrying={list.isFetching} />
      ) : (
        <>
          {last && (
            <p role="status" className="rounded-xl bg-muted p-3 text-sm">
              {t("backoffice.features.lastChange", { name: last.label, state: t(last.enabled ? "backoffice.features.on" : "backoffice.features.off"), time: last.at.toLocaleTimeString("fr-FR") })}
            </p>
          )}
          <ul className="divide-y rounded-2xl border bg-card">
            {(list.data ?? []).map((feature) => (
              <li key={feature.key} className="flex items-center justify-between gap-4 p-4">
                <div>
                  <p id={`feature-${feature.key}`} className="font-medium">{feature.label}</p>
                  <p className="text-sm text-muted-foreground">{t(feature.enabled ? "backoffice.features.on" : "backoffice.features.off")}</p>
                </div>
                <Switch checked={feature.enabled} disabled={!online || toggle.isPending} aria-labelledby={`feature-${feature.key}`} onCheckedChange={() => setTarget(feature)} />
              </li>
            ))}
          </ul>
        </>
      )}
      <AlertDialog open={!!target} onOpenChange={(open) => !open && setTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t(target?.enabled ? "backoffice.features.confirmOffTitle" : "backoffice.features.confirmOnTitle", { name: target?.label })}</AlertDialogTitle>
            <AlertDialogDescription>{t(target?.enabled ? "backoffice.features.confirmOffText" : "backoffice.features.confirmOnText")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("backoffice.features.cancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => void apply()}>{t("backoffice.features.confirm")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {dialog}
    </AccountShell>
  );
};

export default BackofficeFeatures;

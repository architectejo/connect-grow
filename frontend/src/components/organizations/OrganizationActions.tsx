import { useId, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LogOut, Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { OrganizationInternal } from "@/api/types";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useLeaveOrganization } from "@/hooks/use-organizations";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { describeApiError, getApiErrorCode } from "@/lib/api-errors";

/** Carte « Quitter l'organisation » (tous les rôles). `last_owner` reste un message dans la page, pas un blocage de l'interface (D10). */
export function LeaveOrganizationCard({ org, titleKey = "org.home.leaveTitle", bodyKey = "org.home.leaveBody" }: { org: Pick<OrganizationInternal, "id">; titleKey?: string; bodyKey?: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const online = useOnlineStatus();
  const { leaveActive } = useActiveContext();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string>();
  const leave = useLeaveOrganization(org.id, () => leaveActive({ type: "ORGANIZATION", id: org.id }, "left"));
  const titleId = useId();

  const confirm = async () => {
    setError(undefined);
    try {
      await leave.mutateAsync();
      toast.success(t("team.left"));
      navigate("/profiles", { replace: true });
    } catch (err) {
      setOpen(false);
      const code = getApiErrorCode(err);
      if (code === "DENY_RELATION") {
        // Déjà retiré de l'organisation : même issue qu'un départ réussi
        toast.info(t("org.home.alreadyLeft"));
        navigate("/profiles", { replace: true });
        return;
      }
      setError(describeApiError(err, { inOrganization: true }));
    }
  };

  return (
    <section aria-labelledby={titleId} className="rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id={titleId} className="font-display text-lg font-bold">
        {t(titleKey)}
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">{t(bodyKey)}</p>
      {error && (
        <Alert variant="destructive" role="alert" className="mt-3">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      <Button
        type="button"
        variant="outline"
        className="mt-4 border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive"
        disabled={!online || leave.isPending}
        aria-describedby={!online ? `${titleId}-offline` : undefined}
        onClick={() => setOpen(true)}
      >
        <LogOut aria-hidden /> {t("team.leaveConfirm")}
      </Button>
      {!online && (
        <p id={`${titleId}-offline`} className="mt-2 text-xs text-muted-foreground">
          {t("common.offlineAction")}
        </p>
      )}

      <AlertDialog open={open} onOpenChange={(next) => !leave.isPending && setOpen(next)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("team.leaveTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("team.leaveBody")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={leave.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button type="button" variant="destructive" onClick={() => void confirm()} disabled={leave.isPending}>
              {leave.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("team.leaveConfirm")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

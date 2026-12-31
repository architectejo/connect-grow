import { lazy, Suspense, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Plus, UserMinus } from "lucide-react";
import { toast } from "sonner";
import type { ManagedEvent, StaffAssignment } from "@/api/types";
import { FormAlert } from "@/components/auth/FormFields";
import { RestrictionNotice } from "@/components/common/RestrictionNotice";
import { RoleBadge } from "@/components/common/RoleBadge";
import { ErrorState } from "@/components/common/StateViews";
import { NotifyStaffBlock } from "@/components/events/NotifyStaffBlock";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useEventStaff, useRevokeStaff } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { canSeeStaffPanel, classifyStaffRefusal, controlsByRole, isStaffAssignBlocked } from "@/lib/event-staff";
import { hasEnded } from "@/lib/events";
import { formatLongDate } from "@/lib/format";

const AssignStaffDialog = lazy(() => import("@/components/events/AssignStaffDialog").then((m) => ({ default: m.AssignStaffDialog })));

/** « Équipe de contrôle » d'un événement d'organisation (ECA-06-S4, C1). Rien n'est demandé à qui ne gère pas l'équipe. */
export function EventStaffPanel({ event }: { event: ManagedEvent }) {
  const { active } = useActiveContext();
  return canSeeStaffPanel(active, event) ? <StaffSection event={event} /> : null;
}

function StaffSection({ event }: { event: ManagedEvent }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const online = useOnlineStatus();
  const staff = useEventStaff(event.id);
  const revoke = useRevokeStaff(event.id);
  const [dialog, setDialog] = useState({ open: false, session: 0 });
  const [removing, setRemoving] = useState<StaffAssignment | null>(null);
  const [removeError, setRemoveError] = useState<{ kind: "alert"; message: string } | { kind: "restriction"; measure: string | null } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const titleRef = useRef<HTMLHeadingElement>(null);
  const triggerRef = useRef<HTMLElement | null>(null);

  const rows = staff.data ?? [];
  const ended = hasEnded(event);
  const blocked = isStaffAssignBlocked(active);
  const canViewRestrictions = active.capabilities.includes("org.view_restrictions");
  const offlineId = online ? undefined : "staff-offline";

  /** Rend le focus après la fermeture d'une fenêtre ouverte sans déclencheur Radix. */
  const focusLater = (target: () => HTMLElement | null) => window.setTimeout(() => target()?.focus(), 0);

  const openDialog = (trigger: HTMLElement) => {
    triggerRef.current = trigger;
    setDialog((d) => ({ open: true, session: d.session + 1 }));
  };
  const closeDialog = (open: boolean) => {
    setDialog((d) => ({ ...d, open }));
    if (!open) focusLater(() => triggerRef.current);
  };

  const askRemove = (row: StaffAssignment, trigger: HTMLElement) => {
    triggerRef.current = trigger;
    setRemoveError(null);
    setRemoving(row);
  };
  const keep = () => {
    setRemoving(null);
    focusLater(() => triggerRef.current);
  };

  const remove = (row: StaffAssignment) => {
    setRemoveError(null);
    revoke.mutate(row.id, {
      onSuccess: () => {
        const message = t("events.staff.removed", { name: row.display_name });
        setRemoving(null);
        setAnnouncement(message);
        toast.success(message);
        focusLater(() => titleRef.current);
      },
      onError: (error) => {
        const refusal = classifyStaffRefusal(error);
        if (refusal.kind === "not_found") {
          setRemoving(null);
          toast.info(t("events.staff.gone"));
          focusLater(() => titleRef.current);
        } else if (refusal.kind === "permission") {
          setRemoving(null);
          toast.error(t("errors.deny.PERMISSION.org"));
        } else if (refusal.kind === "restriction") {
          setRemoveError({ kind: "restriction", measure: refusal.measure });
        } else if (refusal.kind === "rate_limited") {
          setRemoveError({ kind: "alert", message: t("team.retryLater") });
        } else {
          setRemoveError({ kind: "alert", message: refusal.kind === "message" ? refusal.message : t("errors.generic") });
        }
      },
    });
  };

  return (
    <section aria-labelledby="staff-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <h2 ref={titleRef} id="staff-title" tabIndex={-1} className="font-display text-lg font-bold outline-none">
          {t("events.staff.title")}
        </h2>
        {!ended && !blocked && (
          <Button type="button" className="min-h-11 w-full md:w-auto" disabled={!online} aria-describedby={offlineId} onClick={(e) => openDialog(e.currentTarget)}>
            <Plus aria-hidden /> {t("events.staff.assign")}
          </Button>
        )}
      </div>
      <p className="text-sm text-muted-foreground">{t("events.staff.intro")}</p>
      <p className="text-sm text-muted-foreground">{t("events.staff.roleKept")}</p>
      {ended && <p className="text-sm font-medium">{t("events.staff.ended")}</p>}
      {!ended && blocked && <RestrictionNotice measure="TEAM_CHANGES_BLOCK" organizationId={event.organizer.id} canViewDetail={canViewRestrictions} />}
      {!online && (
        <p id="staff-offline" className="text-sm text-muted-foreground">
          {t("common.offlineAction")}
        </p>
      )}

      {staff.isLoading ? (
        <Skeleton className="h-20 rounded-xl" />
      ) : !staff.data ? (
        <ErrorState className="py-8" onRetry={() => void staff.refetch()} isRetrying={staff.isFetching} />
      ) : rows.length === 0 ? (
        <p className="rounded-xl bg-muted/50 p-4 text-sm">{t("events.staff.empty")}</p>
      ) : (
        <>
          <ul className="space-y-3">
            {rows.map((row) => (
              <li key={row.id} className="flex flex-col gap-3 rounded-xl border p-3 md:flex-row md:items-center md:justify-between">
                <div className="min-w-0 space-y-1">
                  <p className="truncate font-semibold" title={row.display_name}>
                    {row.display_name}
                  </p>
                  <RoleBadge role={row.role} />
                  {controlsByRole(row.role) && <p className="text-xs">{t("events.staff.hasRole")}</p>}
                  <p className="text-xs text-muted-foreground">{t("events.staff.memberSince", { date: formatLongDate(row.joined_at) })}</p>
                  <p className="text-xs text-muted-foreground">{t("events.staff.since", { date: formatLongDate(row.assigned_at) })}</p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  className="min-h-11 shrink-0"
                  disabled={!online}
                  aria-describedby={offlineId}
                  aria-label={t("events.staff.removeNamed", { name: row.display_name })}
                  onClick={(e) => askRemove(row, e.currentTarget)}
                >
                  <UserMinus aria-hidden /> {t("events.staff.remove")}
                </Button>
              </li>
            ))}
          </ul>
          {staff.hasNextPage && (
            <Button type="button" variant="outline" className="min-h-11 w-full" disabled={staff.isFetchingNextPage} onClick={() => void staff.fetchNextPage()}>
              {t("events.loadMore")}
            </Button>
          )}
        </>
      )}

      {!ended && rows.length > 0 && <NotifyStaffBlock event={event} onAnnounce={setAnnouncement} />}

      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>

      {dialog.session > 0 && (
        <Suspense fallback={null}>
          <AssignStaffDialog
            key={dialog.session}
            open={dialog.open}
            onOpenChange={closeDialog}
            event={event}
            assigned={new Set(rows.map((row) => row.membership_id))}
            canViewRestrictions={canViewRestrictions}
            onAnnounce={setAnnouncement}
          />
        </Suspense>
      )}

      <AlertDialog open={!!removing} onOpenChange={(open) => !open && keep()}>
        {removing && (
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>{t("events.staff.removeTitle", { name: removing.display_name })}</AlertDialogTitle>
              <AlertDialogDescription asChild>
                <div className="space-y-2">
                  <p>{t("events.staff.memberSince", { date: formatLongDate(removing.joined_at) })}</p>
                  <p>{t("events.staff.removeBody", { name: removing.display_name })}</p>
                  {controlsByRole(removing.role) && <p className="font-semibold">{t("events.staff.removeRoleNote", { role: t(`role.${removing.role}`) })}</p>}
                </div>
              </AlertDialogDescription>
            </AlertDialogHeader>
            {removeError?.kind === "alert" && <FormAlert message={removeError.message} />}
            {removeError?.kind === "restriction" && (
              <RestrictionNotice measure={removeError.measure} organizationId={event.organizer.id} canViewDetail={canViewRestrictions} />
            )}
            <AlertDialogFooter>
              <AlertDialogCancel className="min-h-11">{t("events.staff.keep")}</AlertDialogCancel>
              <AlertDialogAction
                className="min-h-11 bg-destructive text-destructive-foreground hover:bg-destructive/90"
                disabled={revoke.isPending || !online}
                onClick={(e) => {
                  e.preventDefault(); // la fenêtre se ferme sur la réponse du serveur, pas sur le clic
                  remove(removing);
                }}
              >
                {t("events.staff.remove")}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        )}
      </AlertDialog>
    </section>
  );
}

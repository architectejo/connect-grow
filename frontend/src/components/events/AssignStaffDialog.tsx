import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { ManagedEvent, OrganizationMember, StaffAssignment, Uuid } from "@/api/types";
import { FormAlert } from "@/components/auth/FormFields";
import { ResponsiveDialog } from "@/components/common/ResponsiveDialog";
import { RestrictionNotice } from "@/components/common/RestrictionNotice";
import { RoleBadge } from "@/components/common/RoleBadge";
import { ErrorState } from "@/components/common/StateViews";
import { NotifyStaffBlock } from "@/components/events/NotifyStaffBlock";
import { useRateBlock } from "@/components/team/use-rate-block";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Skeleton } from "@/components/ui/skeleton";
import { useAssignStaff } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useMembersForStaff } from "@/hooks/use-organization-team";
import { classifyStaffRefusal, controlsByRole } from "@/lib/event-staff";
import { formatLongDate } from "@/lib/format";

interface AssignStaffDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  event: ManagedEvent;
  /** Appartenances déjà désignées. */
  assigned: Set<Uuid>;
  canViewRestrictions: boolean;
  onAnnounce: (message: string) => void;
}

type Failure = { kind: "alert"; message: string } | { kind: "restriction"; measure: string | null };

/**
 * Désigner un membre en deux étapes : choisir, puis prévenir. Le parent change `key` à chaque ouverture pour repartir
 * d'un état vierge.
 */
export function AssignStaffDialog({ open, onOpenChange, event, assigned, canViewRestrictions, onAnnounce }: AssignStaffDialogProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const orgId = event.organizer.id;
  const members = useMembersForStaff(orgId);
  const assign = useAssignStaff(event.id);
  const [choice, setChoice] = useState("");
  const [done, setDone] = useState<{ assignment: StaffAssignment; created: boolean } | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [limitReached, setLimitReached] = useState(false);
  const [rateBlocked, blockRate] = useRateBlock();
  const listRef = useRef<HTMLDivElement>(null);
  const doneRef = useRef<HTMLHeadingElement>(null);
  const focused = useRef(false);

  const rows = members.data ?? [];
  const needs = rows.filter((m) => !controlsByRole(m.role));
  const byRole = rows.filter((m) => controlsByRole(m.role));

  useEffect(() => {
    if (done) doneRef.current?.focus();
  }, [done]);

  // Premier choix possible, une seule fois après le chargement
  useEffect(() => {
    if (focused.current || done || !members.data) return;
    focused.current = true;
    listRef.current?.querySelector<HTMLButtonElement>('[role="radio"]:not([disabled])')?.focus();
  }, [members.data, done]);

  const fail = (error: unknown) => {
    const refusal = classifyStaffRefusal(error);
    switch (refusal.kind) {
      case "permission":
        onOpenChange(false);
        toast.error(t("errors.deny.PERMISSION.org"));
        break;
      case "not_found":
        onOpenChange(false);
        toast.error(t("events.manage.notFoundTitle"));
        break;
      case "member":
        setChoice("");
        void members.refetch();
        setFailure({ kind: "alert", message: t("events.staff.errMember") });
        break;
      case "restriction":
        setFailure({ kind: "restriction", measure: refusal.measure });
        break;
      case "event_closed":
        setFailure({ kind: "alert", message: t("events.staff.errEvent") });
        break;
      case "limit":
        setLimitReached(true);
        setFailure({ kind: "alert", message: t("events.staff.errLimit", { count: refusal.limit }) });
        break;
      case "rate_limited":
        blockRate(refusal.seconds);
        setFailure({ kind: "alert", message: t("team.retryLater") });
        break;
      default:
        setFailure({ kind: "alert", message: refusal.message });
    }
  };

  const submit = () => {
    if (!choice) return;
    setFailure(null);
    assign.mutate(choice, {
      onSuccess: (result) => {
        setDone(result);
        onAnnounce(t(result.created ? "events.staff.doneTitle" : "events.staff.alreadyTitle", { name: result.assignment.display_name }));
      },
      onError: fail,
    });
  };

  const again = () => {
    setDone(null);
    setChoice("");
    setFailure(null);
    focused.current = false;
  };

  const row = (member: OrganizationMember) => {
    const id = `staff-pick-${member.membership_id}`;
    const already = assigned.has(member.membership_id);
    return (
      <Label key={member.membership_id} htmlFor={id} className="flex min-h-14 cursor-pointer items-start gap-3 rounded-xl border p-3 font-normal">
        <RadioGroupItem id={id} value={member.membership_id} disabled={already} className="mt-1" />
        <span className="min-w-0 space-y-1">
          <span className="block truncate font-semibold" title={member.display_name}>
            {member.display_name} {member.is_self && <span className="font-normal text-muted-foreground">{t("team.you")}</span>}
          </span>
          <RoleBadge role={member.role} />
          <span className="block text-xs text-muted-foreground">{t("events.staff.memberSince", { date: formatLongDate(member.joined_at) })}</span>
          {already && <span className="block text-xs font-semibold">{t("events.staff.already")}</span>}
        </span>
      </Label>
    );
  };

  const group = (title: string, list: OrganizationMember[]) =>
    list.length > 0 && (
      <div className="space-y-2">
        <h3 className="text-sm font-bold">{title}</h3>
        {list.map(row)}
      </div>
    );

  return (
    <ResponsiveDialog
      open={open}
      onOpenChange={onOpenChange}
      title={t("events.staff.pickTitle")}
      description={t("events.staff.pickDescription")}
    >
      {done ? (
        <div className="space-y-4">
          <h3 ref={doneRef} tabIndex={-1} className="text-lg font-bold outline-none">
            {t(done.created ? "events.staff.doneTitle" : "events.staff.alreadyTitle", { name: done.assignment.display_name })}
          </h3>
          <NotifyStaffBlock event={event} onAnnounce={onAnnounce} />
          <div className="flex flex-col gap-2 sm:flex-row sm:justify-end">
            <Button type="button" variant="outline" className="min-h-11" onClick={again}>
              {t("events.staff.another")}
            </Button>
            <Button type="button" className="min-h-11" onClick={() => onOpenChange(false)}>
              {t("events.staff.done")}
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-4">
          {members.isLoading ? (
            <div className="space-y-2">
              {[0, 1, 2, 3].map((i) => (
                <Skeleton key={i} className="h-14 rounded-xl" />
              ))}
            </div>
          ) : !members.data ? (
            <ErrorState className="py-8" description={t("team.loadError")} onRetry={() => void members.refetch()} isRetrying={members.isFetching} />
          ) : (
            <>
              {rows.length === 1 && rows[0].is_self && <p className="text-sm text-muted-foreground">{t("events.staff.onlyYou")}</p>}
              <RadioGroup ref={listRef} value={choice} onValueChange={setChoice} aria-label={t("events.staff.pickTitle")} className="space-y-3">
                {group(t("events.staff.groupNeeds"), needs)}
                {group(t("events.staff.groupRole"), byRole)}
              </RadioGroup>
              {members.hasNextPage && (
                <Button type="button" variant="outline" className="min-h-11 w-full" disabled={members.isFetchingNextPage} onClick={() => void members.fetchNextPage()}>
                  {t("team.loadMore")}
                </Button>
              )}
            </>
          )}
          <p className="text-sm text-muted-foreground">
            {t("events.staff.notInList")}{" "}
            <Link to={`/organizations/${orgId}/team`} className="font-semibold text-primary underline">
              {t("events.staff.openTeam")}
            </Link>
          </p>
          {failure?.kind === "alert" && <FormAlert message={failure.message} />}
          {failure?.kind === "restriction" && <RestrictionNotice measure={failure.measure} organizationId={orgId} canViewDetail={canViewRestrictions} />}
          {!online && (
            <p id="staff-pick-offline" className="text-sm text-muted-foreground">
              {t("common.offlineAction")}
            </p>
          )}
          <div className="sticky bottom-0 flex justify-end gap-2 bg-background py-2">
            <Button type="button" variant="outline" className="min-h-11" onClick={() => onOpenChange(false)}>
              {t("events.staff.cancel")}
            </Button>
            <Button
              type="button"
              className="min-h-11"
              disabled={!choice || !online || assign.isPending || limitReached || rateBlocked}
              aria-describedby={online ? undefined : "staff-pick-offline"}
              onClick={submit}
            >
              {assign.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("events.staff.confirm")}
            </Button>
          </div>
        </div>
      )}
    </ResponsiveDialog>
  );
}

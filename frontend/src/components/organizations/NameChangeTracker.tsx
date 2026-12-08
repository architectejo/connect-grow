import { useId, useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Clock, Loader2 } from "lucide-react";
import type { NameChangeRequest, OrganizationInternal } from "@/api/types";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { NameChangeDocuments } from "@/components/organizations/NameChangeDocuments";
import { NameChangeStatusBadge } from "@/components/organizations/NameChangeStatusBadge";
import { useOrganizationAnnouncer } from "@/components/organizations/organization-announcer";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useCancelNameChangeRequest } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode } from "@/lib/api-errors";
import { formatLongDate } from "@/lib/format";
import { isOpenNameChange } from "@/lib/name-change";

interface NameChangeTrackerProps {
  org: Pick<OrganizationInternal, "id" | "org_type" | "capabilities" | "my_role">;
  request: NameChangeRequest;
  /** Relire la liste des demandes (la demande n'est plus ouverte, ou vient d'être annulée). */
  onStale: () => void;
  /** Place le focus sur la section « Justificatifs » (demande qui vient d'être créée). */
  focusDocuments?: boolean;
}

/**
 * E26 : suivi d'une demande. L'ancien nom reste le nom public tant que la demande est ouverte ; le nouveau nom est toujours
 * accompagné de « En cours de vérification » et jamais d'une mention de vérification (règle 3). Aucune pièce, aucune identité de
 * personne : le serveur ne renvoie que `is_mine`.
 */
export function NameChangeTracker({ org, request, onStale, focusDocuments }: NameChangeTrackerProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { announce } = useOrganizationAnnouncer();
  const cancel = useCancelNameChangeRequest(org.id);
  const [confirming, setConfirming] = useState(false);
  const [cancelError, setCancelError] = useState<string>();
  const titleId = useId();
  const open = isOpenNameChange(request.status);
  const canCancel = open && (request.is_mine || org.my_role === "OWNER");
  const showNewDisplay = request.proposed_display_name !== "";
  const showNewLegal = request.proposed_legal_name !== "";

  const doCancel = async () => {
    setCancelError(undefined);
    try {
      await cancel.mutateAsync(request.id);
      setConfirming(false);
      announce(t("nameChange.cancel.done"));
    } catch (error) {
      const code = getApiErrorCode(error);
      if (code === "name_change_not_open" || code === "name_change_request_not_found") {
        setConfirming(false);
        announce(t("nameChange.err.notOpen"));
        onStale();
      } else {
        // `DENY_PERMISSION` (administrateur principal non effectif) et autres refus : le message reste dans la fenêtre
        setCancelError(describeApiError(error, { inOrganization: true }));
      }
    }
  };

  const body = request.status === "REJECTED" ? (request.decision_reason ? t(`nameChange.decision.${request.decision_reason}`, { defaultValue: t("nameChange.decision.other") }) : t("nameChange.decision.other")) : t(`nameChange.statusBody.${request.status}`, { defaultValue: "" });

  return (
    <section aria-labelledby={titleId} className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={titleId} className="font-display text-lg font-bold">
          {t("nameChange.trackerTitle")}
        </h2>
        <NameChangeStatusBadge status={request.status} />
      </div>
      {body && <p className="text-sm text-muted-foreground">{body}</p>}
      {request.status === "REJECTED" && request.decision_reason === "new_entity_required" && (
        <Button asChild variant="link" className="h-auto p-0">
          <Link to="/organizations/new">{t("nameChange.createOrg")}</Link>
        </Button>
      )}

      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">{t("nameChange.typeShort")}</dt>
        <dd className="font-medium">{t(`nameChange.type.${request.change_type}`, { defaultValue: request.change_type })}</dd>
      </dl>
      <p className="text-sm text-muted-foreground">
        {t("nameChange.requestedOn", { date: formatLongDate(request.requested_at) })}
        {request.is_mine && <> ({t("nameChange.byYou")})</>}
      </p>

      <dl className="space-y-2 rounded-xl bg-muted/50 p-4 text-sm">
        {open && (
          <div>
            <dt className="text-muted-foreground">{t("nameChange.publicName")}</dt>
            <dd className="font-semibold">{request.current_display_name}</dd>
          </div>
        )}
        {showNewDisplay && (
          <div>
            <dt className="text-muted-foreground">{t("nameChange.proposedDisplay")}</dt>
            <dd className="flex flex-wrap items-center gap-2 font-semibold">
              {request.proposed_display_name}
              {open && (
                <span className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium text-muted-foreground">
                  <Clock className="h-3 w-3" aria-hidden /> {t("nameChange.underVerification")}
                </span>
              )}
            </dd>
          </div>
        )}
        {open && request.current_legal_name !== "" && (
          <div>
            <dt className="text-muted-foreground">{t("nameChange.currentLegal")}</dt>
            <dd className="font-semibold">{request.current_legal_name}</dd>
          </div>
        )}
        {showNewLegal && (
          <div>
            <dt className="text-muted-foreground">{t("nameChange.proposedLegal")}</dt>
            <dd className="flex flex-wrap items-center gap-2 font-semibold">
              {request.proposed_legal_name}
              {open && (
                <span className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium text-muted-foreground">
                  <Clock className="h-3 w-3" aria-hidden /> {t("nameChange.underVerification")}
                </span>
              )}
            </dd>
          </div>
        )}
      </dl>

      {request.note && (
        <div className="text-sm">
          <p className="text-muted-foreground">{t("nameChange.noteShown")}</p>
          <p className="whitespace-pre-line">{request.note}</p>
        </div>
      )}

      {open && <NameChangeDocuments org={org} request={request} onStale={onStale} focusTitle={focusDocuments} />}

      {canCancel && (
        <div>
          <Button type="button" variant="outline" className="min-h-11 border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive" disabled={!online || cancel.isPending} onClick={() => setConfirming(true)}>
            {t("nameChange.cancel.open")}
          </Button>
          {!online && <p className="mt-2 text-xs text-muted-foreground">{t("common.offlineAction")}</p>}
        </div>
      )}

      <AlertDialog
        open={confirming}
        onOpenChange={(next) => {
          if (cancel.isPending) return;
          setConfirming(next);
          if (!next) setCancelError(undefined);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("nameChange.cancel.title")}</AlertDialogTitle>
            <AlertDialogDescription>{t("nameChange.cancel.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          {cancelError && (
            <p role="alert" className="text-sm font-medium text-destructive">
              {cancelError}
            </p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={cancel.isPending} autoFocus>
              {t("nameChange.cancel.back")}
            </AlertDialogCancel>
            <Button type="button" variant="destructive" onClick={() => void doCancel()} disabled={cancel.isPending || !online}>
              {cancel.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("nameChange.cancel.confirm")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

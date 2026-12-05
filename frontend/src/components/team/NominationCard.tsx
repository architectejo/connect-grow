import type { Ref } from "react";
import { Clock, Crown, Hourglass, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { PrimaryAdminNomination } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";

export type NominationCardVariant = "target" | "manager";

interface NominationCardProps {
  nomination: PrimaryAdminNomination;
  /** `target` : la nomination me vise ; `manager` : nominations en cours (Administrateur principal, administrateur). */
  variant: NominationCardVariant;
  orgName: string;
  online: boolean;
  offlineHintId?: string;
  /** Premier bouton de la carte : récupère le focus à la fermeture d'un dialogue. */
  actionRef?: Ref<HTMLButtonElement>;
  /** Titre de la carte (`tabIndex={-1}`) : cible de focus après une acceptation mise en revue. */
  headingRef?: Ref<HTMLHeadingElement>;
  onAccept: (nomination: PrimaryAdminNomination) => void;
  onDecline: (nomination: PrimaryAdminNomination) => void;
  /** Retirer mon acceptation pendant la revue (route `decline/`, contrat §7.3.3). */
  onWithdraw: (nomination: PrimaryAdminNomination) => void;
  onCancel: (nomination: PrimaryAdminNomination) => void;
}

/** Badge d'état : icône et texte (la couleur n'est jamais seule). */
function StatusBadge({ status }: { status: PrimaryAdminNomination["status"] }) {
  const { t } = useTranslation();
  const Icon = status === "PENDING_REVIEW" ? Clock : Hourglass;
  return (
    <Badge variant="outline" className="gap-1 whitespace-nowrap">
      <Icon className="h-3 w-3" aria-hidden />
      {t(`nomination.status.${status === "PENDING_REVIEW" ? "PENDING_REVIEW" : "PENDING_ACCEPTANCE"}`)}
    </Badge>
  );
}

/**
 * Carte de nomination d'un Administrateur principal (spec D2 §4.6). Noms abrégés seulement ; ni `nomination_id` ni
 * `membership_id` affichés ; aucun niveau d'assurance (seulement `requires_review`, formulé « l'équipe Connecte+ vérifie
 * la nomination », jamais comme un badge). L'échéance est affichée telle que reçue, jamais recalculée.
 */
export function NominationCard({ nomination, variant, orgName, online, offlineHintId, actionRef, headingRef, onAccept, onDecline, onWithdraw, onCancel }: NominationCardProps) {
  const { t } = useTranslation();
  const offline = !online ? offlineHintId : undefined;
  const review = nomination.status === "PENDING_REVIEW";
  const initiator = nomination.initiated_by_display_name || t("nomination.unknownInitiator");
  const transferNote =
    nomination.kind === "TRANSFER" && nomination.initiator_new_role ? (
      <p className="text-sm">{t("nomination.transferNote", { initiator, role: t(`role.${nomination.initiator_new_role}`) })}</p>
    ) : null;
  const expires = <p className="text-sm text-muted-foreground">{t("nomination.expires", { date: formatDateTime(nomination.expires_at) })}</p>;
  const badges = (
    <div className="flex flex-wrap items-center gap-2">
      <Badge variant="secondary" className="gap-1 whitespace-nowrap">
        <Crown className="h-3 w-3" aria-hidden />
        {t(`nomination.kind.${nomination.kind}`)}
      </Badge>
      <StatusBadge status={nomination.status} />
    </div>
  );

  if (variant === "target") {
    return (
      <li className="space-y-2 rounded-2xl border bg-card p-4">
        {badges}
        <h4 ref={headingRef} tabIndex={-1} className="font-semibold outline-none">
          {t(review ? "nomination.target.reviewTitle" : "nomination.target.title")}
        </h4>
        {review ? (
          <p className="text-sm">{t("nomination.target.reviewBody")}</p>
        ) : (
          <>
            <p className="text-sm">{t("nomination.target.body", { initiator, org: orgName })}</p>
            <p className="text-sm text-muted-foreground">{t("nomination.target.duties")}</p>
          </>
        )}
        {transferNote}
        {!review && nomination.requires_review && <p className="text-sm">{t("nomination.target.reviewNote")}</p>}
        {expires}
        {review ? (
          <div className="flex flex-col gap-2 sm:flex-row">
            <Button
              ref={actionRef}
              type="button"
              variant="outline"
              className="min-h-11 w-full sm:w-auto"
              disabled={!online}
              aria-describedby={offline}
              onClick={() => onWithdraw(nomination)}
            >
              <X aria-hidden />
              {t("nomination.target.withdraw")}
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-2 sm:flex-row">
            <Button ref={actionRef} type="button" className="min-h-11 w-full sm:w-auto" disabled={!online} aria-describedby={offline} onClick={() => onAccept(nomination)}>
              {t("nomination.target.accept")}
            </Button>
            <Button
              type="button"
              variant="outline"
              className="min-h-11 w-full text-destructive hover:text-destructive sm:w-auto"
              disabled={!online}
              aria-describedby={offline}
              onClick={() => onDecline(nomination)}
            >
              <X aria-hidden />
              {t("nomination.target.decline")}
            </Button>
          </div>
        )}
      </li>
    );
  }

  const target = nomination.target.display_name;
  let proposedBy = t("nomination.byUnknown");
  if (nomination.is_mine) proposedBy = t("nomination.byMe");
  else if (nomination.initiated_by_display_name) proposedBy = t("nomination.by", { name: nomination.initiated_by_display_name });
  return (
    <li className="space-y-2 rounded-2xl border bg-card p-4">
      {badges}
      <h4 ref={headingRef} tabIndex={-1} className="font-semibold outline-none">
        {target}
      </h4>
      <p className="text-sm text-muted-foreground">
        {proposedBy}
      </p>
      {transferNote}
      <p className="text-sm">{t(review ? "nomination.manager.waitingReview" : "nomination.manager.waitingTarget", { name: target })}</p>
      {expires}
      {nomination.can_cancel && (
        <Button
          ref={actionRef}
          type="button"
          variant="outline"
          className="min-h-11 w-full sm:w-auto"
          disabled={!online}
          aria-describedby={offline}
          aria-label={t("nomination.manager.cancelAria", { name: target })}
          onClick={() => onCancel(nomination)}
        >
          <X aria-hidden />
          {t("nomination.manager.cancel")}
        </Button>
      )}
    </li>
  );
}

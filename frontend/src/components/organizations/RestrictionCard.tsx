import { useId, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarX, CheckCircle2, Clock } from "lucide-react";
import type { OrganizationRestriction, RequiredActionCode, RestrictionStatus, Uuid } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatLongDate } from "@/lib/format";
import { HELP_LINKS } from "@/lib/help";
import { isKnownMeasure } from "@/lib/organization-state";
import { scopeLabel } from "@/lib/team";

/** Ce que l'utilisateur peut faire depuis la carte : le lien de l'action requise n'apparaît que s'il est réalisable (spec §3.4). */
export interface RestrictionLinks {
  organizationId: Uuid;
  /** `org.verification_submit` exerçable. */
  canSubmitDocuments: boolean;
  /** `org.edit_profile` exerçable. */
  canEditProfile: boolean;
  /** L'organisation est disponible ET c'est le profil actif : le tableau de bord montre alors ses offres. */
  canSeeOffers: boolean;
}

const STATUS_ICONS: Record<RestrictionStatus, typeof Clock> = { ACTIVE: Clock, LIFTED: CheckCircle2, EXPIRED: CalendarX };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-0.5 md:grid-cols-[12rem_1fr] md:gap-4">
      <dt className="text-sm font-semibold text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm text-foreground">{children}</dd>
    </div>
  );
}

/** Lien de l'action requise : un seul, cible d'au moins 44 px. `null` si l'action n'a pas de lien réalisable. */
function ActionLink({ code, links }: { code: RequiredActionCode; links: RestrictionLinks }) {
  const { t } = useTranslation();
  const link = (to: string, label: string, external = false) => (
    <Button asChild variant="link" className="h-auto min-h-11 justify-start p-0">
      {external ? <a href={to}>{label}</a> : <Link to={to}>{label}</Link>}
    </Button>
  );
  switch (code) {
    case "SUBMIT_DOCUMENTS":
      return links.canSubmitDocuments ? link(`/organizations/${links.organizationId}/verification`, t("restriction.actionLink.SUBMIT_DOCUMENTS")) : null;
    case "UPDATE_PROFILE":
      return links.canEditProfile ? link(`/organizations/${links.organizationId}/edit`, t("restriction.actionLink.UPDATE_PROFILE")) : null;
    case "REGULARIZE_GOVERNANCE":
      return HELP_LINKS.governance ? link(HELP_LINKS.governance, t("restriction.actionLink.help"), true) : null;
    case "CONTACT_SUPPORT":
      return HELP_LINKS.restrictions ? link(HELP_LINKS.restrictions, t("restriction.actionLink.help"), true) : null;
    case "REMOVE_CONTENT":
      return links.canSeeOffers ? link("/dashboard", t("restriction.actionLink.REMOVE_CONTENT")) : null;
    default:
      return null;
  }
}

/**
 * Une carte = une restriction (spec L1-17 §3.4). Textes du serveur (`category.label`, `explanation`, `communicated_reason`,
 * `required_action.detail`) affichés tels quels ; libellés de mesure et d'action traduits ici. Divulgation `LIMITED` : texte fixe,
 * jamais le `null` du serveur. Jamais de note interne, d'auteur ni d'origine : ils ne sont pas dans l'API (règle 10).
 * `compact` (historique) : titre, statut, catégorie, dates seulement.
 */
export function RestrictionCard({ restriction, compact = false, links }: { restriction: OrganizationRestriction; compact?: boolean; links: RestrictionLinks }) {
  const { t } = useTranslation();
  const titleId = useId();
  const known = isKnownMeasure(restriction.measure);
  const StatusIcon = STATUS_ICONS[restriction.status] ?? Clock;
  const reason = restriction.disclosure === "LIMITED" ? <span className="text-muted-foreground">{t("restriction.reasonLimited")}</span> : restriction.communicated_reason;
  const action = restriction.required_action;
  const appeal = restriction.appeal;

  return (
    <article aria-labelledby={titleId} className="rounded-2xl border bg-card p-5 shadow-soft">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <h3 id={titleId} className="font-display text-lg font-bold">
          {known ? t(`restriction.measure.${restriction.measure}.label`) : t("errors.restriction.generic")}
        </h3>
        <Badge variant="outline" className="gap-1 whitespace-nowrap">
          <StatusIcon className="h-3 w-3" aria-hidden />
          {t(`restriction.status.${restriction.status}`)}
        </Badge>
      </header>

      <dl className="mt-3 space-y-3">
        <Row label={t("restriction.field.category")}>{restriction.category.label}</Row>
        {!compact && restriction.explanation && (
          <Row label={t("restriction.field.explanation")}>
            <span className="whitespace-pre-line">{restriction.explanation}</span>
          </Row>
        )}
        {!compact && reason && <Row label={t("restriction.field.reason")}>{reason}</Row>}
        {!compact && known && (
          <Row label={t("restriction.field.scope")}>
            {t(`restriction.measure.${restriction.measure}.effect`)} · {scopeLabel(restriction.scope, t)}
          </Row>
        )}
        <Row label={t("restriction.field.since")}>{formatLongDate(restriction.since)}</Row>
        {!compact && (
          <Row label={t("restriction.field.until")}>{restriction.ends_at ? formatLongDate(restriction.ends_at) : t("restriction.untilLifted")}</Row>
        )}
        {restriction.status === "LIFTED" && restriction.lifted_at && <Row label={t("restriction.status.LIFTED")}>{t("restriction.liftedOn", { date: formatLongDate(restriction.lifted_at) })}</Row>}
        {restriction.status === "EXPIRED" && restriction.ends_at && <Row label={t("restriction.status.EXPIRED")}>{t("restriction.expiredOn", { date: formatLongDate(restriction.ends_at) })}</Row>}
        {!compact && (
          <Row label={t("restriction.field.action")}>
            <p>{t(`restriction.action.${action.code}`)}</p>
            {action.detail && <p className="mt-1 whitespace-pre-line">{action.detail}</p>}
            {restriction.status === "ACTIVE" && <ActionLink code={action.code} links={links} />}
          </Row>
        )}
        {!compact && (
          <Row label={t("restriction.field.appeal")}>
            {appeal.mode === "SUPPORT_REQUEST" ? (
              <>
                <p>
                  {t("restriction.appeal.available")}
                  {appeal.deadline ? ` ${t("restriction.appeal.deadline", { date: formatLongDate(appeal.deadline) })}` : ""}
                </p>
                {HELP_LINKS.appeal && (
                  <Button asChild variant="link" className="h-auto min-h-11 justify-start p-0">
                    <a href={HELP_LINKS.appeal}>{t("restriction.appeal.link")}</a>
                  </Button>
                )}
              </>
            ) : (
              t("restriction.appeal.none")
            )}
          </Row>
        )}
      </dl>
    </article>
  );
}

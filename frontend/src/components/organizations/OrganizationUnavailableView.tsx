import { useEffect, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Archive, Hourglass, PauseCircle, type LucideIcon } from "lucide-react";
import type { ClosureResponse, UnavailableOrganization } from "@/api/types";
import { PageHeader, RoleBadge, UserAvatar } from "@/components/common";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { CancelClosureCard } from "@/components/organizations/CancelClosureCard";
import { CloseOrganizationCard } from "@/components/organizations/CloseOrganizationCard";
import { LeaveOrganizationCard } from "@/components/organizations/OrganizationActions";
import { OrganizationStatusBadges } from "@/components/organizations/OrganizationStatusBadge";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useOrganization } from "@/hooks/use-organizations";
import { formatLongDate } from "@/lib/format";
import { HELP_LINKS } from "@/lib/help";
import { isPastDate, organizationBadgeKinds, organizationStates } from "@/lib/organization-state";
import { cn } from "@/lib/utils";

const BLOCKED = ["offers", "profile", "verification", "messages", "team"] as const;

function StateBlock({ icon: Icon, tone, title, children }: { icon: LucideIcon; tone: "warning" | "neutral"; title: string; children: ReactNode }) {
  return (
    <Alert role={undefined} className={cn("bg-background", tone === "warning" ? "border-warning/60" : "border-border")}>
      <Icon className={cn("h-4 w-4", tone === "neutral" && "text-muted-foreground")} aria-hidden />
      <h2 className="mb-1 text-base font-semibold leading-tight">{title}</h2>
      <AlertDescription className="space-y-2 text-foreground">{children}</AlertDescription>
    </Alert>
  );
}

/**
 * Vue en lecture seule d'une organisation suspendue, en fermeture ou archivée (spec L1-17 §4, amende L0-09). Un bloc par axe,
 * dans l'ordre : cycle de vie (fermeture ou archivage) puis suspension. Tout vient de `lifecycle_status` et `restrictions` (le champ
 * `status` déprécié n'est pas lu). Détail des restrictions réservé aux détenteurs de `org.view_restrictions` ; jamais de motif,
 * d'auteur ni de note interne (règle 10). Rien n'est grisé : les actions impossibles sont absentes.
 */
export function OrganizationUnavailableView({ org }: { org: UnavailableOrganization }) {
  const { t } = useTranslation();
  const location = useLocation();
  const online = useOnlineStatus();
  const states = organizationStates(org);
  const capabilities = org.capabilities ?? [];
  const closing = states.lifecycle === "CLOSING";
  const archived = states.lifecycle === "ARCHIVED";
  const { suspended } = states;
  const canLeave = capabilities.includes("org.leave");
  const canCancel = closing && capabilities.includes("org.archive");
  const canClose = suspended && !closing && !archived && capabilities.includes("org.archive");
  const adminRole = org.role === "OWNER" || org.role === "ADMIN";
  const showMeasuresLink = states.canViewRestrictions && (suspended || states.targetedMeasures.length > 0);

  // Date d'effet : réponse de la demande passée dans l'état de navigation, sinon `internal/` (permise en CLOSING, refusée si suspendue)
  const navClosure = (location.state as { closure?: ClosureResponse } | null)?.closure;
  const closure = navClosure && navClosure.organization_id === org.id ? navClosure : undefined;
  const needsLookup = closing && !suspended && !closure?.closure_effective_at && online && capabilities.includes("org.view_internal");
  const internal = useOrganization(needsLookup ? org.id : undefined);
  const effectiveAt = closure?.closure_effective_at ?? internal.data?.lifecycle?.closure_effective_at ?? null;
  const obligations = closure?.pending_obligations ?? [];

  const badgeKinds = organizationBadgeKinds(states, { includeRestricted: false });
  const firstBadge = badgeKinds[0] ?? "SUSPENDED";
  useEffect(() => {
    const previous = document.title;
    document.title = t("org.unavailable.pageTitle", { name: org.name, status: t(`org.status.${firstBadge}`) });
    return () => {
      document.title = previous;
    };
  }, [org.name, firstBadge, t]);

  const detailButton = (variant: "default" | "outline") => (
    <Button asChild variant={variant} className="min-h-11">
      <Link to={`/organizations/${org.id}/restrictions`}>{t("org.unavailable.seeDetail")}</Link>
    </Button>
  );
  const restrictionsLink = (
    <Button asChild variant="link" className="h-auto min-h-11 p-0">
      <Link to={`/organizations/${org.id}/restrictions`}>{t("org.unavailable.seeRestrictions")}</Link>
    </Button>
  );

  return (
    <div className="max-w-2xl">
      <PageHeader
        eyebrow={t(`orgType.${org.org_type}`)}
        title={
          <span className="flex items-center gap-3">
            <UserAvatar src={org.photo} name={org.name} size="md" shape="square" />
            <span className="min-w-0 truncate" title={org.name}>
              {org.name}
            </span>
          </span>
        }
        actions={<OrganizationStatusBadges org={org} includeRestricted={false} />}
      />

      <div className="space-y-4">
        {closing && (
          <StateBlock icon={Hourglass} tone="warning" title={t("org.unavailable.title.CLOSING")}>
            {effectiveAt ? (
              <p>{isPastDate(effectiveAt) ? t("org.unavailable.effectivePending") : t("org.unavailable.effectiveAt", { date: formatLongDate(effectiveAt) })}</p>
            ) : (
              suspended && <p>{t("org.unavailable.closingNoDate")}</p>
            )}
            <p>{t("org.unavailable.body.CLOSING")}</p>
            {obligations.length > 0 && (
              <div>
                <p>{t("org.closure.obligationsIntro")}</p>
                <ul className="mt-1 list-disc pl-5">
                  {obligations.map((code) => (
                    <li key={code}>{t(`org.closure.obligation.${["payments_open", "refunds_open", "tickets_sold", "subscriptions_active", "provider_unavailable"].includes(code) ? code : "other"}`)}</li>
                  ))}
                </ul>
              </div>
            )}
            {showMeasuresLink && !suspended && restrictionsLink}
          </StateBlock>
        )}

        {archived && (
          <StateBlock icon={Archive} tone="neutral" title={t("org.unavailable.title.ARCHIVED")}>
            <p>{t("org.unavailable.body.ARCHIVED")}</p>
            {org.lifecycle_origin === "CONNECTE_PLUS" && <p>{t("org.unavailable.archivedByConnecte")}</p>}
            {adminRole ? (
              HELP_LINKS.restoration ? (
                <>
                  <p>{t("org.unavailable.restoration.available")}</p>
                  <Button asChild variant="link" className="h-auto min-h-11 p-0">
                    <a href={HELP_LINKS.restoration}>{t("org.unavailable.restoration.link")}</a>
                  </Button>
                </>
              ) : (
                <p>{t("org.unavailable.restoration.noLink")}</p>
              )
            ) : (
              <p>{t("org.unavailable.recourse.ARCHIVED.other")}</p>
            )}
            {showMeasuresLink && !suspended && restrictionsLink}
          </StateBlock>
        )}

        {suspended && (
          <StateBlock icon={PauseCircle} tone="warning" title={t("org.unavailable.title.SUSPENDED")}>
            <p>{t("org.unavailable.body.SUSPENDED")}</p>
            {org.migrated_from_business && <p>{t("org.unavailable.migrated")}</p>}
            {states.canViewRestrictions ? detailButton(canCancel ? "outline" : "default") : <p>{t("org.unavailable.recourse.SUSPENDED.other")}</p>}
          </StateBlock>
        )}

        {canCancel && <CancelClosureCard org={org} />}

        <section aria-labelledby="unavailable-role" className="rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="unavailable-role" className="font-display text-lg font-bold">
            {t("org.home.roleTitle")}
          </h2>
          <div className="mt-2">
            <RoleBadge role={org.role} />
            <p className="mt-2 text-sm text-muted-foreground">{t(`role.${org.role}_desc`)}</p>
          </div>
        </section>

        <section aria-labelledby="unavailable-blocked" className="rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="unavailable-blocked" className="font-display text-lg font-bold">
            {t("org.unavailable.blockedTitle")}
          </h2>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
            {BLOCKED.map((key) => (
              <li key={key}>{t(`org.unavailable.blocked.${key}`)}</li>
            ))}
          </ul>
        </section>

        {canClose && <CloseOrganizationCard org={{ id: org.id, name: org.name, capabilities, suspended }} />}
        {canLeave && <LeaveOrganizationCard org={org} bodyKey="org.unavailable.leaveBody" />}
      </div>
    </div>
  );
}

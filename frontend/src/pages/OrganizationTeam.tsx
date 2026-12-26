import { Suspense, lazy, useCallback, useId, useRef, useState } from "react";
import { UserPlus } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { OrganizationInternal } from "@/api/types";
import { PageHeader, RoleBadge } from "@/components/common";
import { QuotaPanel } from "@/components/billing/Quota";
import { LeaveOrganizationCard } from "@/components/organizations/OrganizationActions";
import { useOrganizationAnnouncer } from "@/components/organizations/organization-announcer";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { InvitationsPanel, type InvitationsPanelHandle } from "@/components/team/InvitationsPanel";
import { MembersPanel } from "@/components/team/MembersPanel";
import { TeamPendingActions } from "@/components/team/TeamPendingActions";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useQuota } from "@/hooks/use-quota";
import { billingAccess } from "@/lib/billing";
import { ORGANIZATION_ROLES, invitableRoles } from "@/lib/team";
import { cn } from "@/lib/utils";

// Le dialogue est chargé à l'ouverture, pas avec la page (réseau faible)
const InviteDialog = lazy(() => import("@/components/team/InviteDialog").then((m) => ({ default: m.InviteDialog })));

type TeamTab = "members" | "invitations";

/**
 * Équipe d'une organisation (L1-01, E6) : section « À traiter » (nominations d'administrateur principal, F5 ; demandes d'accès
 * à confirmer, F2-bis), membres, changement de rôle, proposition comme administrateur principal, retrait.
 * Pour les rôles qui gèrent les membres (`org.manage_members`) : bouton « Inviter une personne » et onglet « Invitations »
 * (requête à l'ouverture de l'onglet seulement). Une seule région `aria-live` annonce le résultat des actions.
 */
function TeamContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  // Région vivante unique : celle de la page d'organisation (spec L1-17 §13)
  const { announce: setAnnouncement } = useOrganizationAnnouncer();
  const [rolesOpen, setRolesOpen] = useState(false);
  const [tab, setTab] = useState<TeamTab>("members");
  const [inviteOpen, setInviteOpen] = useState(false);
  const online = useOnlineStatus();
  const inviteButton = useRef<HTMLButtonElement>(null);
  const reviewHint = useRef<HTMLParagraphElement>(null);
  const reviewHintId = useId();
  /** Vrai déclencheur de la fenêtre (bouton d'en-tête ou action de l'état vide) : il récupère le focus à la fermeture. */
  const opener = useRef<HTMLElement | null>(null);
  // Déclencheur passé explicitement : sous Safari, un clic ne donne pas le focus au bouton (activeElement reste body)
  const openInvite = (trigger?: HTMLElement) => {
    const active = document.activeElement;
    opener.current = trigger ?? (active instanceof HTMLElement && active !== document.body ? active : null);
    setInviteOpen(true);
  };
  const invitations = useRef<InvitationsPanelHandle>(null);
  const membersHeading = useRef<HTMLHeadingElement>(null);
  const pendingHeading = useRef<HTMLHeadingElement>(null);
  /** Demande de focus sur « À traiter » après l'envoi d'une proposition (la carte y apparaît après rechargement). */
  const [pendingFocus, setPendingFocus] = useState(0);
  const requestPendingFocus = useCallback(() => setPendingFocus((n) => n + 1), []);
  // Nomination acceptée et aboutie : le menu de la page change ; le titre de la page reçoit le focus
  const pageTitle = useRef<HTMLHeadingElement>(null);
  const focusPageTitle = useCallback(() => pageTitle.current?.focus(), []);
  // Section « À traiter » disparue après une action : titre de la liste des membres (onglet Membres affiché d'abord)
  const focusMembers = useCallback(() => {
    setTab("members");
    requestAnimationFrame(() => requestAnimationFrame(() => (membersHeading.current ?? inviteButton.current)?.focus()));
  }, []);

  const closeInvite = (created: boolean) => {
    setInviteOpen(false);
    if (created) {
      // La nouvelle ligne apparaît dans l'onglet Invitations (rechargé par la création)
      setTab("invitations");
      requestAnimationFrame(() => requestAnimationFrame(() => invitations.current?.focusHeading()));
    } else
      requestAnimationFrame(() => {
        const target = opener.current?.isConnected ? opener.current : inviteButton.current;
        // Bouton désactivé entre-temps (organisation en revue, équipe complète) : le focus va sur l'explication
        if (target instanceof HTMLButtonElement && target.disabled) (reviewHint.current ?? document.getElementById(quotaHintId))?.focus();
        else target?.focus();
      });
  };

  const canManage = org.capabilities.includes("org.manage_members");
  // Bouton et dialogue d'invitation seulement s'il existe au moins un rôle que l'acteur peut déléguer
  const canInvite = canManage && invitableRoles(org.my_role).length > 0;
  // Revue de création (contrat §7.4.1) : bouton visible mais désactivé, avec l'explication ; le dialogue ne s'ouvre pas
  const underReview = org.governance?.under_review === true;
  // Quota de membres (ECA-03) : lu pour l'organisation de la page, quel que soit le profil actif. En erreur, rien n'est bloqué.
  const teamQuota = useQuota("CAP-TEAM-MEMBER", { enabled: canManage, organizationId: org.id });
  const teamFull = !!teamQuota.quota?.atLimit;
  const quotaHintId = useId();
  const inviteHintIds = [underReview ? reviewHintId : "", teamFull ? quotaHintId : ""].filter(Boolean).join(" ") || undefined;
  const canBuy = billingAccess({ type: "ORGANIZATION", role: org.my_role, capabilities: org.capabilities, confirmed: true }).canBuy;
  // Les formules s'achètent pour le profil actif : le lien n'est proposé que sous celui de cette organisation
  const { active: profile } = useActiveContext();
  const otherProfile = !(profile.type === "ORGANIZATION" && profile.id === org.id);
  return (
          <div className="mx-auto max-w-4xl">
            <PageHeader
              title={t("team.title")}
              titleRef={pageTitle}
              actions={
                canInvite && (
                  <Button
                    ref={inviteButton}
                    type="button"
                    className="min-h-11 w-full md:w-auto"
                    disabled={!online || underReview || teamFull}
                    aria-describedby={inviteHintIds}
                    onClick={(event) => openInvite(event.currentTarget)}
                  >
                    <UserPlus aria-hidden />
                    {t("team.invite.open")}
                  </Button>
                )
              }
            />
            {canInvite && underReview && (
              <p id={reviewHintId} ref={reviewHint} tabIndex={-1} className="mb-4 text-sm text-muted-foreground outline-none">
                {t("team.invite.underReviewHint")}
              </p>
            )}
            {canManage && <QuotaPanel state={teamQuota} hintId={quotaHintId} canBuy={canBuy} isOrganization otherProfile={otherProfile} className="mb-4" />}
            <TeamPendingActions
              org={org}
              onAnnounce={setAnnouncement}
              onFocusFallback={focusMembers}
              onRoleChanged={focusPageTitle}
              focusRequest={pendingFocus}
              headingRef={pendingHeading}
            />

            {canManage ? (
              <Tabs value={tab} onValueChange={(next) => setTab(next as TeamTab)}>
                <TabsList className="mb-4 h-auto w-full sm:w-auto" aria-label={t("team.tabs.label")}>
                  <TabsTrigger value="members" className="min-h-11 flex-1 sm:flex-none">
                    {t("team.tabs.members")}
                  </TabsTrigger>
                  <TabsTrigger value="invitations" className="min-h-11 flex-1 sm:flex-none">
                    {t("team.tabs.invitations")}
                  </TabsTrigger>
                </TabsList>
                <TabsContent value="members">
                  <MembersPanel org={org} onAnnounce={setAnnouncement} headingRef={membersHeading} onNominated={requestPendingFocus} />
                </TabsContent>
                <TabsContent value="invitations">
                  <InvitationsPanel ref={invitations} org={org} onAnnounce={setAnnouncement} onInvite={openInvite} canInvite={canInvite} inviteBlockedHintId={inviteHintIds} />
                </TabsContent>
              </Tabs>
            ) : (
              <MembersPanel org={org} onAnnounce={setAnnouncement} headingRef={membersHeading} onNominated={requestPendingFocus} />
            )}

            <Suspense fallback={null}>
              {inviteOpen && canInvite && <InviteDialog orgId={org.id} orgName={org.name} actorRole={org.my_role} online={online} onClose={closeInvite} onAnnounce={setAnnouncement} />}
            </Suspense>

            <div className="mt-6 grid gap-4 lg:grid-cols-2">
              <section aria-labelledby="team-your-role" className="rounded-2xl border bg-card p-5 shadow-soft">
                <h2 id="team-your-role" className="font-display text-lg font-bold">
                  {t("team.yourRole")}
                </h2>
                <div className="mt-2">
                  <RoleBadge role={org.my_role} />
                  <p className="mt-2 text-sm text-muted-foreground">{t(`role.${org.my_role}_desc`)}</p>
                </div>
              </section>

              <LeaveOrganizationCard org={org} titleKey="team.leaveTitle" bodyKey="org.home.leaveBody" />
            </div>

            <Collapsible open={rolesOpen} onOpenChange={setRolesOpen} className="mt-6 rounded-2xl border bg-card p-5 shadow-soft">
              <h2 className="font-display text-lg font-bold">
                <CollapsibleTrigger className="flex min-h-11 w-full items-center justify-between text-left">{t("team.rolesTitle")}</CollapsibleTrigger>
              </h2>
              <CollapsibleContent>
                <ul className="mt-3 divide-y">
                  {ORGANIZATION_ROLES.map((role) => {
                    const mine = role === org.my_role;
                    return (
                      <li key={role} aria-current={mine ? "true" : undefined} className={cn("flex flex-col gap-1 py-3 sm:flex-row sm:items-start sm:gap-4", mine && "-mx-2 rounded-lg bg-primary/5 px-2")}>
                        <div className="flex shrink-0 items-center gap-2 sm:w-52">
                          <RoleBadge role={role} />
                          {mine && <span className="text-xs font-semibold text-primary">{t("team.yourRole")}</span>}
                        </div>
                        <p className="text-sm text-muted-foreground">{t(`role.${role}_desc`)}</p>
                      </li>
                    );
                  })}
                </ul>
                <p className="mt-3 text-sm text-muted-foreground">{t("team.rolesOwnerNote")}</p>
              </CollapsibleContent>
            </Collapsible>
          </div>
  );
}

const OrganizationTeam = () => <OrganizationPage section="team">{(org) => <TeamContent org={org} />}</OrganizationPage>;

export default OrganizationTeam;

import { Fragment, useEffect, type ReactNode } from "react";
import { Link, NavLink, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type { OrganizationInternal } from "@/api/types";
import { AccessDenied, ErrorState } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AccountShell } from "@/components/layout/AccountShell";
import { OrganizationAnnouncerProvider } from "@/components/organizations/organization-announcer";
import { OrganizationStateBanners } from "@/components/organizations/OrganizationStateBanners";
import { OrganizationUnavailableView } from "@/components/organizations/OrganizationUnavailableView";
import { useOptionalActiveContext } from "@/contexts/ActiveContextContext";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useOrganization } from "@/hooks/use-organizations";
import { organizationDeniedKey } from "@/lib/api-errors";
import { centerWhenActive } from "@/lib/scroll";
import { cn } from "@/lib/utils";

export type OrganizationSection = "overview" | "profile" | "verification" | "team" | "jobs" | "tenders" | "social";

function OrganizationTabs({ org, section }: { org: OrganizationInternal; section: OrganizationSection }) {
  const { t } = useTranslation();
  const canEdit = org.capabilities.includes("org.edit_profile");
  const tabs = [
    { key: "overview", to: `/organizations/${org.id}`, end: true },
    // Éditeur et analyste n'ont pas de formulaire : le profil public suffit pour lire
    ...(canEdit ? [{ key: "profile", to: `/organizations/${org.id}/edit`, end: false }] : []),
    { key: "verification", to: `/organizations/${org.id}/verification`, end: false },
    { key: "team", to: `/organizations/${org.id}/team`, end: false },
    // Diffusion sur Facebook (L2-10) : réservée à `org.edit_profile`
    ...(canEdit ? [{ key: "social", to: `/organizations/${org.id}/social`, end: false }] : []),
    // Emplois et appels d'offres (DEMO-E) : chacun visible avec sa capacité de lecture interne (le serveur reste le juge)
    ...(org.capabilities.includes("job.view_internal") ? [{ key: "jobs", to: `/organizations/${org.id}/jobs`, end: false }] : []),
    ...(org.capabilities.includes("offer.view_internal") ? [{ key: "tenders", to: `/organizations/${org.id}/tenders`, end: false }] : []),
  ];
  return (
    <nav aria-label={t("org.tabs.aria")} className="-mx-4 mb-6 flex gap-2 overflow-x-auto px-4 pb-1 scrollbar-none">
      {tabs.map((tab) => (
        <NavLink
          key={tab.key}
          to={tab.to}
          end={tab.end}
          ref={centerWhenActive}
          aria-current={tab.key === section ? "page" : undefined}
          className={cn(
            "shrink-0 rounded-full border px-4 py-2 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            tab.key === section ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
          )}
        >
          {t(`org.tabs.${tab.key}`)}
        </NavLink>
      ))}
    </nav>
  );
}

interface OrganizationPageProps {
  section: OrganizationSection;
  /** Contenu, rendu une fois l'organisation chargée et accessible. */
  children: (org: OrganizationInternal) => ReactNode;
  /** Sans sous-menu (formulaire de modification sans onglets). */
  hideTabs?: boolean;
}

/**
 * Gabarit des pages `organizations/:id/*` : charge `OrganizationInternal` et traite les états
 * (chargement, erreur avec « Réessayer », refus DENY_RELATION / DENY_SECURITY / DENY_OBJECT_STATE) et rend les bannières d'état (E18, E20 :
 * restriction, gouvernance, inactivité) ainsi que la région d'annonce unique de la page (spec L1-17 §13).
 * L'organisation vient du chemin : le profil actif n'a pas à être celui de l'organisation (ADR 0006 §6.4).
 */
export function OrganizationPage({ section, children, hideTabs }: OrganizationPageProps) {
  const { t } = useTranslation();
  const { id } = useParams();
  const { unavailable = [], isLoading: contextsLoading = false, isError: contextsError = false, refetch: refetchContexts } = useOptionalActiveContext() ?? {};
  const online = useOnlineStatus();
  // Une organisation suspendue ou archivée se lit dans `contexts/`, jamais dans `internal/` (qui répondrait 403)
  const unavailableOrg = unavailable.find((org) => org.id === id);
  const query = useOrganization(contextsLoading || unavailableOrg ? undefined : id);

  // Relecture unique à l'ouverture (en ligne) : une organisation réactivée entre-temps réapparaît dans `results`
  const unavailableId = unavailableOrg?.id;
  useEffect(() => {
    if (unavailableId && online) refetchContexts?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- une seule fois par organisation ouverte
  }, [unavailableId]);

  let body: ReactNode;
  if (unavailableOrg) {
    body = <OrganizationUnavailableView org={unavailableOrg} />;
  } else if (contextsLoading || query.isLoading) {
    body = (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-32 w-full rounded-2xl" />
        <Skeleton className="h-32 w-full rounded-2xl" />
      </div>
    );
  } else if (query.isError) {
    const deniedKey = organizationDeniedKey(query.error);
    // Refus d'état (suspendue, archivée) alors que la liste des profils n'a pas pu être lue : on ne devine pas
    const stateDenied = deniedKey === "org.denied.accountRestricted" || deniedKey === "org.denied.archived";
    body = deniedKey && !(stateDenied && contextsError) ? (
      <AccessDenied
        description={t(deniedKey)}
        action={
          <Button asChild variant="outline">
            <Link to="/profiles">{t("context.myProfiles")}</Link>
          </Button>
        }
      />
    ) : (
      <ErrorState description={t("org.loadError")} onRetry={() => (deniedKey ? refetchContexts?.() : void query.refetch())} isRetrying={query.isFetching} />
    );
  } else if (query.data) {
    body = (
      <>
        {/* E18 et E20 : sur toutes les sections, pour tous les rôles (contrat §7.6, spec L1-17 §5.1) */}
        <OrganizationStateBanners org={query.data} />
        {!hideTabs && <OrganizationTabs org={query.data} section={section} />}
        {/* Remontage à chaque organisation : fenêtres, saisies et mots de passe ne survivent jamais à un changement d'organisation */}
        <Fragment key={query.data.id}>{children(query.data)}</Fragment>
      </>
    );
  }

  return (
    <AccountShell hideMobileNav>
      <OrganizationAnnouncerProvider>{body}</OrganizationAnnouncerProvider>
    </AccountShell>
  );
}

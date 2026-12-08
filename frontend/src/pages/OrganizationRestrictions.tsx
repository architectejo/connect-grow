import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, CheckCircle2, Loader2 } from "lucide-react";
import { AccessDenied, EmptyState, ErrorState, PageHeader, UserAvatar } from "@/components/common";
import { AccountShell } from "@/components/layout/AccountShell";
import { OrganizationStatusBadges } from "@/components/organizations/OrganizationStatusBadge";
import { RestrictionCard, type RestrictionLinks } from "@/components/organizations/RestrictionCard";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useOrganizationRestrictions } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode, organizationDeniedKey } from "@/lib/api-errors";
import { orderedMeasures, organizationStates } from "@/lib/organization-state";

/**
 * E19 : restrictions d'une organisation (spec L1-17 §3). Page sans onglet : elle se lit sous suspension, en fermeture et archivée,
 * où `internal/` est refusé ; l'en-tête vient donc de `contexts/`. `org.view_restrictions` : cartes détaillées ; autres rôles : seulement
 * ce qui est bloqué, sans aucun appel à `restrictions/`. Lecture seule : aucun membre ne lève une restriction.
 */
const OrganizationRestrictions = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const online = useOnlineStatus();
  const { contexts, unavailable, active, isLoading, isError, refetch } = useActiveContext();
  const [showHistory, setShowHistory] = useState(false);
  const reloaded = useRef(false);

  const results = contexts.find((c) => c.type === "ORGANIZATION" && c.id === id);
  const found = results ?? unavailable.find((org) => org.id === id);
  const states = found ? organizationStates(found) : null;
  const canView = states?.canViewRestrictions === true;

  const current = useOrganizationRestrictions(id, { enabled: canView });
  const history = useOrganizationRestrictions(id, { history: true, enabled: canView && showHistory });

  // Rôle changé entre-temps (403 DENY_PERMISSION) : une seule relecture de `contexts/`, puis la vue réduite
  const permissionDenied = current.isError && getApiErrorCode(current.error) === "DENY_PERMISSION";
  useEffect(() => {
    if (permissionDenied && !reloaded.current) {
      reloaded.current = true;
      refetch();
    }
  }, [permissionDenied, refetch]);

  useEffect(() => {
    if (!found) return;
    const previous = document.title;
    document.title = t("restrictions.pageTitle", { name: found.name });
    return () => {
      document.title = previous;
    };
  }, [found, t]);

  let body;
  if (isLoading && !found) {
    body = (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-48 w-full rounded-2xl" />
        <Skeleton className="h-48 w-full rounded-2xl" />
      </div>
    );
  } else if (!found || !states) {
    body = isError ? (
      <ErrorState description={t("restrictions.loadError")} onRetry={refetch} />
    ) : (
      <AccessDenied
        description={t("org.denied.relation")}
        action={
          <Button asChild variant="outline">
            <Link to="/profiles">{t("context.myProfiles")}</Link>
          </Button>
        }
      />
    );
  } else {
    const links: RestrictionLinks = {
      organizationId: found.id,
      canSubmitDocuments: found.capabilities.includes("org.verification_submit"),
      canEditProfile: found.capabilities.includes("org.edit_profile"),
      canSeeOffers: !!results && active.type === "ORGANIZATION" && active.id === found.id,
    };
    const effective = (current.data?.pages.flatMap((page) => page.results) ?? []).filter((item) => item.status === "ACTIVE");
    const past = (history.data?.pages.flatMap((page) => page.results) ?? []).filter((item) => item.status !== "ACTIVE");
    const denied = current.isError ? organizationDeniedKey(current.error) : null;

    let content;
    if (!canView || permissionDenied) {
      // Vue réduite (spec §3.5) : ce qui est bloqué, sans catégorie, motif ni date ; aucune requête
      const measures = orderedMeasures(found.restrictions);
      content =
        measures.length === 0 ? (
          <EmptyState icon={CheckCircle2} title={t("restrictions.empty.title")} description={t("restrictions.empty.body")} />
        ) : (
          <section aria-labelledby="restrictions-reduced" className="rounded-2xl border bg-card p-5 shadow-soft">
            <h2 id="restrictions-reduced" className="font-display text-lg font-bold">
              {t("restrictions.reduced.title")}
            </h2>
            <ul className="mt-2 space-y-3">
              {measures.map((measure) => (
                <li key={measure}>
                  <p className="text-sm font-semibold">{t(`restriction.measure.${measure}.label`)}</p>
                  <p className="text-sm text-muted-foreground">{t(`restriction.measure.${measure}.effect`)}</p>
                </li>
              ))}
            </ul>
            <p className="mt-4 text-sm text-muted-foreground">{t("restrictions.reduced.who")}</p>
          </section>
        );
    } else if (current.isLoading) {
      content = (
        <div className="space-y-4" aria-busy="true">
          <Skeleton className="h-48 w-full rounded-2xl" />
          <Skeleton className="h-48 w-full rounded-2xl" />
        </div>
      );
    } else if (current.isError && !current.data) {
      content =
        denied === "org.denied.relation" || denied === "org.denied.accountRestricted" ? (
          <AccessDenied description={t(denied)} />
        ) : (
          <ErrorState description={describeApiError(current.error, { inOrganization: true, fallback: t("restrictions.loadError") })} onRetry={() => void current.refetch()} isRetrying={current.isFetching} />
        );
    } else {
      content = (
        <>
          {current.isError && <p className="mb-3 text-sm text-muted-foreground">{t("restrictions.stale")}</p>}
          {effective.length === 0 ? (
            <EmptyState icon={CheckCircle2} title={t("restrictions.empty.title")} description={t("restrictions.empty.body")} />
          ) : (
            <section aria-labelledby="restrictions-active" className="space-y-4">
              <h2 id="restrictions-active" className="font-display text-lg font-bold">
                {t("restrictions.activeHeading", { count: effective.length })}
              </h2>
              {effective.map((restriction) => (
                <RestrictionCard key={restriction.id} restriction={restriction} links={links} />
              ))}
              {current.hasNextPage && (
                <Button type="button" variant="outline" className="min-h-11" disabled={current.isFetchingNextPage || !online} onClick={() => void current.fetchNextPage()}>
                  {current.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                  {t("restrictions.loadMore")}
                </Button>
              )}
            </section>
          )}

          {!showHistory ? (
            <div className="mt-6">
              <Button type="button" variant="outline" className="min-h-11" disabled={!online} aria-describedby={!online ? "restrictions-offline" : undefined} onClick={() => setShowHistory(true)}>
                {t("restrictions.showHistory")}
              </Button>
              {!online && (
                <p id="restrictions-offline" className="mt-2 text-xs text-muted-foreground">
                  {t("common.offlineAction")}
                </p>
              )}
            </div>
          ) : (
            <section aria-labelledby="restrictions-history" className="mt-6 space-y-3" aria-busy={history.isLoading}>
              <h2 id="restrictions-history" className="font-display text-lg font-bold">
                {t("restrictions.historyHeading")}
              </h2>
              {history.isLoading ? (
                <Skeleton className="h-24 w-full rounded-2xl" />
              ) : history.isError && !history.data ? (
                <ErrorState description={t("restrictions.loadError")} onRetry={() => void history.refetch()} isRetrying={history.isFetching} />
              ) : past.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("restrictions.historyEmpty")}</p>
              ) : (
                past.map((restriction) => <RestrictionCard key={restriction.id} restriction={restriction} links={links} compact />)
              )}
            </section>
          )}
        </>
      );
    }

    body = (
      <div className="max-w-2xl">
        <Button asChild variant="link" className="mb-2 h-auto min-h-11 p-0">
          <Link to={`/organizations/${found.id}`}>
            <ArrowLeft aria-hidden /> {t("restrictions.back")}
          </Link>
        </Button>
        <PageHeader
          eyebrow={t(`orgType.${found.org_type}`)}
          title={
            <span className="flex items-center gap-3">
              <UserAvatar src={found.photo} name={found.name} size="md" shape="square" />
              <span className="min-w-0 truncate" title={found.name}>
                {found.name}
              </span>
            </span>
          }
          description={t("restrictions.title")}
          actions={<OrganizationStatusBadges org={found} />}
        />
        {content}
      </div>
    );
  }

  return <AccountShell>{body}</AccountShell>;
};

export default OrganizationRestrictions;

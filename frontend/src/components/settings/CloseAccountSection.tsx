import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/common";
import { useAccountDeletionBlockers } from "@/hooks/use-account";
import type { AccountDeletionBlockers } from "@/api/types";

type Blocker = AccountDeletionBlockers["organizations"][number];

/** Libellé de chaque statut d'organisation (clés complètes, vues par le garde-fou i18n). */
const STATUS_LABEL_KEYS: Record<string, string> = {
  SUSPENDED: "settings.closeAccount.status_SUSPENDED",
  ACTIVE: "settings.closeAccount.status_ACTIVE",
};

/** Cible de l'action suggérée par le serveur pour lever le blocage. */
export function blockerActionPath(blocker: Blocker): string {
  const base = `/organizations/${blocker.organization_id}`;
  if (blocker.suggested_action === "transfer_ownership") return `${base}/team`;
  if (blocker.suggested_action === "wait_for_unsuspension") return `${base}/restrictions`;
  return base;
}

export function CloseAccountSection() {
  const { t } = useTranslation();
  const query = useAccountDeletionBlockers();
  const data = query.data;
  const blocked = !!data && (data.organizations.length > 0 || data.has_other_blocker);

  return (
    <section className="space-y-4 border-t pt-6" aria-labelledby="close-account-title">
      <h2 id="close-account-title" className="font-bold">{t("settings.closeAccount.title")}</h2>
      <p className="text-sm text-muted-foreground">{t("settings.closeAccount.intro")}</p>

      {query.isPending && (
        <div role="status" aria-label={t("settings.closeAccount.loading")}>
          <Skeleton className="h-16 w-full rounded-xl" />
        </div>
      )}
      {query.isError && (
        <ErrorState
          description={t("settings.closeAccount.loadFailed")}
          onRetry={() => query.refetch()}
          isRetrying={query.isFetching}
        />
      )}
      {data && !blocked && <p className="text-sm font-medium text-success">{t("settings.closeAccount.ready")}</p>}
      {data && blocked && (
        <div role="alert" className="space-y-3 rounded-xl border border-destructive/40 bg-destructive/5 p-4">
          <p className="font-semibold">{t("settings.closeAccount.blockedTitle")}</p>
          <ul className="space-y-3">
            {data.organizations.map((org) => (
              <li key={org.organization_id} className="text-sm">
                <p>
                  {t("settings.closeAccount.orgBlocker", { name: org.name, count: org.other_members_count })}{" "}
                  {STATUS_LABEL_KEYS[org.status] && (
                    <span className="text-muted-foreground">({t(STATUS_LABEL_KEYS[org.status])})</span>
                  )}
                </p>
                <Link to={blockerActionPath(org)} className="font-semibold text-primary underline-offset-2 hover:underline">
                  {t(`settings.closeAccount.${org.suggested_action}`)}
                </Link>
              </li>
            ))}
            {data.has_other_blocker && <li className="text-sm">{t("settings.closeAccount.otherBlocker")}</li>}
          </ul>
        </div>
      )}

      <div className="space-y-1 rounded-xl border p-4 text-sm">
        <p className="font-semibold">{t("settings.closeAccount.keptTitle")}</p>
        <p className="text-muted-foreground">{t("settings.closeAccount.kept")}</p>
        <p className="text-muted-foreground">{t("settings.closeAccount.removed")}</p>
      </div>

      <p className="text-xs text-muted-foreground">{t("settings.closeAccount.requestHint")}</p>
      <Button asChild variant="outline" disabled={blocked}>
        <Link to="/aide/contact">{t("settings.closeAccount.requestClosure")}</Link>
      </Button>
    </section>
  );
}

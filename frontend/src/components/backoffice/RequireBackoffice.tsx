import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import type { User } from "@/api/types";
import { AccessDenied } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { useAuth } from "@/contexts/AuthContext";
import { loginPath } from "@/lib/auth-paths";
import { backofficeHome, canSeeFeatures, canSeeFinance, canUseBackoffice } from "@/lib/staff";

interface Props {
  children: ReactNode;
  /** Droit d'affichage exigé ; par défaut, un droit back-office quelconque. */
  allow?: (user: User | null) => boolean;
}

/** Réserve une page du back-office : connexion d'abord, puis écran « accès refusé » sans droit (le serveur reste juge). */
export function RequireBackoffice({ children, allow = canUseBackoffice }: Props) {
  const { t } = useTranslation();
  const { user, isAuthenticated, isLoading } = useAuth();
  const location = useLocation();
  if (!isAuthenticated) return <Navigate to={loginPath(location.pathname + location.search)} replace />;
  if (isLoading || !user)
    return (
      <AppShell withFooter={false}>
        <div className="flex justify-center py-20">
          <Loader2 className="h-8 w-8 animate-spin text-primary" aria-label={t("states.loading")} />
        </div>
      </AppShell>
    );
  if (!allow(user))
    return (
      <AppShell withFooter={false}>
        <AccessDenied description={t("backoffice.denied")} />
      </AppShell>
    );
  return <>{children}</>;
}

export const allowFeatures = (user: User | null) => canSeeFeatures(user);
export const allowFinance = (user: User | null) => canSeeFinance(user);

/** `/admin` : renvoie vers la première page accessible. */
export function BackofficeIndex() {
  const { user } = useAuth();
  return <Navigate to={backofficeHome(user) ?? "/"} replace />;
}

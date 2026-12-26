import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import type { QuotaRead } from "@/hooks/use-quota";
import { quotaKind, quotaLimitText, type QuotaState } from "@/lib/quota";
import { cn } from "@/lib/utils";

/** Qui regarde : le lien vers les formules n'est proposé qu'à une personne qui peut acheter. */
export interface QuotaViewer {
  canBuy: boolean;
  isOrganization: boolean;
  /** L'écran porte sur une organisation qui n'est pas le profil actif : un achat irait à un autre profil. */
  otherProfile?: boolean;
}

/** Encart neutre (jamais rouge : un quota n'est ni une faute ni une erreur). */
export function QuotaMessage({ id, role, className, children }: { id?: string; role?: "status" | "alert"; className?: string; children: ReactNode }) {
  return (
    <div id={id} role={role} tabIndex={id ? -1 : undefined} className={cn("space-y-1 rounded-xl border bg-muted/60 p-3 text-sm text-foreground", className)}>
      {children}
    </div>
  );
}

/** Suite discrète d'une limite atteinte : les formules, ou la personne à contacter. */
export function QuotaUpgrade({ upgradeAvailable, limitedScope, canBuy, isOrganization, otherProfile }: QuotaViewer & { upgradeAvailable: boolean; limitedScope?: boolean }) {
  const { t } = useTranslation();
  const buyer = canBuy && !limitedScope;
  if (buyer && upgradeAvailable) {
    if (otherProfile) return <p>{t("quota.selectProfile")}</p>;
    return (
      <p>
        <Link to="/plans" className="font-semibold text-primary underline underline-offset-2">
          {t("quota.seePlans")}
        </Link>
      </p>
    );
  }
  return !buyer && isOrganization ? <p>{t("quota.contactOwner")}</p> : null;
}

interface QuotaPanelProps extends QuotaViewer {
  state: QuotaRead<QuotaState>;
  /** Identifiant du texte de limite : à donner en `aria-describedby` au bouton désactivé. */
  hintId: string;
  /** Écrans d'action (éditeur, corbeille) : rien tant que la limite n'est pas atteinte, et ni squelette ni erreur. */
  blockedOnly?: boolean;
  /** Précision propre à l'écran, sous le texte de limite. */
  note?: string;
  className?: string;
}

/** Jauge d'usage : « 7 sur 10 offres actives », puis le texte de la limite quand elle est atteinte ou dépassée. */
export function QuotaPanel({ state, hintId, canBuy, isOrganization, otherProfile, blockedOnly = false, note, className }: QuotaPanelProps) {
  const { t } = useTranslation();
  const { quota } = state;

  if (!blockedOnly && state.isLoading) {
    return (
      <div role="status" aria-label={t("quota.loading")} className={className}>
        <Skeleton className="h-16 rounded-2xl" />
      </div>
    );
  }
  if (!blockedOnly && state.isError) {
    return (
      <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground", className)}>
        <p>{t("quota.loadError")}</p>
        <Button type="button" variant="outline" size="sm" className="min-h-11" disabled={state.isFetching} onClick={state.retry}>
          {t("common.retry")}
        </Button>
      </div>
    );
  }
  if (!quota || (blockedOnly && !quota.atLimit)) return null;

  const kind = quotaKind(quota.capability);
  const usage =
    quota.limit === null ? t(`quota.${kind}.unlimited`, { count: quota.used }) : t(`quota.${kind}.usage`, { count: quota.limit, used: quota.used });

  return (
    <div className={cn("space-y-3 rounded-2xl border bg-card p-4 shadow-soft", className)}>
      <p className="text-sm font-semibold tabular-nums">{usage}</p>
      {quota.limit !== null && quota.limit > 0 && (
        // Barre décorative : le texte au-dessus dit la même chose aux lecteurs d'écran
        <Progress aria-hidden value={Math.min(100, (quota.used / quota.limit) * 100)} className="h-2" />
      )}
      {quota.atLimit && (
        <QuotaMessage id={hintId}>
          <p>{quotaLimitText(quota.capability, quota.limit, quota.used)}</p>
          {note && <p>{note}</p>}
          <QuotaUpgrade upgradeAvailable={quota.upgradeAvailable} limitedScope={quota.limitedScope} canBuy={canBuy} isOrganization={isOrganization} otherProfile={otherProfile} />
        </QuotaMessage>
      )}
    </div>
  );
}

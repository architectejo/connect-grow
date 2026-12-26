import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useOnlineStatus } from "@/hooks/use-online-status";
import type { QuotaRead } from "@/hooks/use-quota";
import { isNetworkError } from "@/lib/api-errors";
import { describeBillingError } from "@/lib/billing";
import { apiErrorCode } from "@/lib/errors";
import { formatLongDate } from "@/lib/format";
import { includesNoCredit, lacksCredits, quotaDenial, type CreditState } from "@/lib/quota";
import { QuotaMessage, QuotaUpgrade, type QuotaViewer } from "./Quota";

interface CreditBalanceProps extends QuotaViewer {
  state: QuotaRead<CreditState>;
  /** Crédits demandés par la formule choisie, ou `null` si elle n'est pas finançable par crédit. */
  cost: number | null;
  /** Identifiant de l'explication, pour les commandes désactivées. */
  hintId: string;
  /** Formule sans aucun crédit : au plus une mention discrète des formules, jamais un encart. */
  discreet?: boolean;
}

/** Crédits restants et échéance ; explication neutre quand ils ne suffisent pas. */
export function CreditBalance({ state, cost, hintId, discreet = false, canBuy, isOrganization }: CreditBalanceProps) {
  const { t } = useTranslation();
  const { quota: credit } = state;

  if (state.isLoading) {
    return (
      <div role="status" aria-label={t("quota.loading")}>
        <Skeleton className="h-12 rounded-xl" />
      </div>
    );
  }
  if (state.isError) {
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
        <p>{t("quota.loadError")}</p>
        <Button type="button" variant="outline" size="sm" className="min-h-11" disabled={state.isFetching} onClick={state.retry}>
          {t("common.retry")}
        </Button>
      </div>
    );
  }
  if (!credit || (!credit.unlimited && credit.remaining === null)) return null;
  if (discreet && includesNoCredit(credit)) {
    if (!credit.upgradeAvailable || credit.limitedScope || !canBuy) return null;
    return (
      <p className="text-xs text-muted-foreground">
        {t("quota.credit.plansMention")}{" "}
        <Link to="/plans" className="font-semibold text-primary underline underline-offset-2">
          {t("quota.seePlans")}
        </Link>
      </p>
    );
  }

  const remaining = credit.remaining ?? 0;
  const short = cost !== null && lacksCredits(credit, cost);
  const balance = credit.unlimited
    ? t("quota.credit.unlimited")
    : remaining > 0
      ? credit.resetsAt
        ? t(credit.severalEntitlements ? "quota.credit.balanceNextExpiry" : "quota.credit.balanceUntil", { count: remaining, date: formatLongDate(credit.resetsAt) })
        : t("quota.credit.balance", { count: remaining })
      : t(includesNoCredit(credit) ? "quota.credit.none" : "quota.credit.full");

  return (
    <QuotaMessage id={hintId}>
      <p className="font-semibold">{balance}</p>
      {short && remaining > 0 && <p>{t("quota.credit.notEnough")}</p>}
      {!credit.unlimited && (short || remaining === 0) && (
        <QuotaUpgrade upgradeAvailable={credit.upgradeAvailable} limitedScope={credit.limitedScope} canBuy={canBuy} isOrganization={isOrganization} />
      )}
    </QuotaMessage>
  );
}

interface CreditSubmitProps {
  cost: number;
  blocked: boolean;
  isPending: boolean;
  error: unknown;
  hintId: string;
  onSubmit: () => void;
}

/** Financement par crédit : aucun opérateur ni numéro ; la promotion est diffusée par le serveur, jamais annoncée « payée ». */
export function CreditSubmit({ cost, blocked, isPending, error, hintId, onSubmit }: CreditSubmitProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const message = error ? (isNetworkError(error) ? t("quota.credit.network") : describeBillingError(error)) : "";

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">{t("quota.credit.note")}</p>
      {!!error &&
        (quotaDenial(error) ? (
          <QuotaMessage role="alert">
            <p>{message}</p>
          </QuotaMessage>
        ) : (
          <Alert variant="destructive" role="alert">
            <AlertDescription className="space-y-1">
              <p>{message}</p>
              {apiErrorCode(error) === "idempotency_conflict" && (
                <Link to="/billing" className="font-semibold underline">
                  {t("pay.track.seeAll")}
                </Link>
              )}
            </AlertDescription>
          </Alert>
        ))}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}
      <Button
        type="button"
        className="min-h-12 w-full"
        disabled={blocked || isPending || !online}
        aria-describedby={blocked ? hintId : undefined}
        onClick={onSubmit}
      >
        {isPending && <Loader2 className="animate-spin" aria-hidden />}
        {isPending ? t("quota.credit.sending") : t("quota.credit.use", { count: cost })}
      </Button>
    </div>
  );
}

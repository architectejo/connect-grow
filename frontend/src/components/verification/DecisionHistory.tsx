import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/common";
import { useVerificationHistory } from "@/hooks/use-organizations";
import { formatLongDate } from "@/lib/format";
import type { Uuid } from "@/api/types";

/** Historique des décisions de vérification (motifs inclus), pour les titulaires de `org.verification_submit`. */
export function DecisionHistory({ organizationId }: { organizationId: Uuid }) {
  const { t } = useTranslation();
  const history = useVerificationHistory(organizationId);

  return (
    <section aria-labelledby="verif-history" className="mt-6 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="verif-history" className="font-display text-lg font-bold">
        {t("verif.history.title")}
      </h2>
      {history.isLoading ? (
        <div className="mt-3 space-y-2" aria-busy="true">
          <Skeleton className="h-12 rounded-xl" />
          <Skeleton className="h-12 rounded-xl" />
        </div>
      ) : history.isError ? (
        <ErrorState description={t("verif.history.error")} onRetry={() => history.refetch()} isRetrying={history.isFetching} />
      ) : (history.data ?? []).length === 0 ? (
        <p className="mt-2 text-sm text-muted-foreground">{t("verif.history.empty")}</p>
      ) : (
        <>
          <ul className="mt-3 divide-y">
            {(history.data ?? []).map((item) => (
              <li key={item.id} className="py-3 text-sm">
                <p className="font-semibold">
                  {t(`kyc.docs.${item.document_type}.title`, { defaultValue: item.document_type_label })}
                  <span className="font-normal text-muted-foreground">
                    {" "}
                    · {t(`verif.history.decision.${item.decision}`, { defaultValue: item.decision })} · {formatLongDate(item.decided_at)}
                  </span>
                </p>
                {item.expires_at && <p className="text-muted-foreground">{t("verif.history.validUntil", { date: formatLongDate(item.expires_at) })}</p>}
                {item.reason && (
                  <p className="mt-1 rounded-lg bg-muted/50 p-2">
                    <span className="font-semibold">{t("verif.history.reason")}</span>
                    {item.reason}
                  </p>
                )}
              </li>
            ))}
          </ul>
          {history.hasNextPage && (
            <Button type="button" variant="outline" className="mt-3" onClick={() => history.fetchNextPage()} disabled={history.isFetchingNextPage}>
              {t("verif.history.more")}
            </Button>
          )}
        </>
      )}
    </section>
  );
}

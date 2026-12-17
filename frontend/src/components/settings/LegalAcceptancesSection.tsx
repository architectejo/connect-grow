import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { FileText } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/common";
import type { LegalKind } from "@/api/types";
import { LEGAL_PATHS, useMyLegal } from "@/hooks/use-legal";
import { formatLongDate } from "@/lib/format";

const TITLE_KEYS: Record<LegalKind, string> = { cgu: "legal.cgu.title", confidentialite: "legal.confidentialite.title" };

/** « Documents acceptés » (ECA-04) : versions acceptées des CGU et de la politique, avec la date. */
export function LegalAcceptancesSection() {
  const { t } = useTranslation();
  const query = useMyLegal();
  const acceptances = query.data?.acceptances ?? [];

  return (
    <section className="space-y-4 border-t pt-6" aria-labelledby="legal-acceptances-title">
      <h2 id="legal-acceptances-title" className="font-bold">{t("legal.acceptances.title")}</h2>
      <p className="text-sm text-muted-foreground">{t("legal.acceptances.intro")}</p>

      {query.isPending ? (
        <div role="status" aria-label={t("legal.acceptances.loading")} className="space-y-2">
          <Skeleton className="h-14 w-full rounded-xl" />
          <Skeleton className="h-14 w-full rounded-xl" />
        </div>
      ) : query.isError ? (
        <ErrorState description={t("legal.acceptances.error")} onRetry={() => void query.refetch()} isRetrying={query.isRefetching} className="py-8" />
      ) : (
        <>
          {acceptances.length === 0 ? (
            <p className="rounded-xl border p-4 text-sm text-muted-foreground">{t("legal.acceptances.empty")}</p>
          ) : (
            <ul className="space-y-2">
              {acceptances.map((item) => {
                const known = item.document in TITLE_KEYS;
                const label = known ? t(TITLE_KEYS[item.document]) : item.document;
                return (
                  <li key={`${item.document}-${item.version}-${item.accepted_at}`} className="flex flex-wrap items-center gap-3 rounded-xl border p-4">
                    <FileText className="h-5 w-5 shrink-0 text-primary" aria-hidden />
                    <div className="min-w-0 flex-1">
                      <p className="font-semibold">{label}</p>
                      <p className="text-sm text-muted-foreground">
                        {t("legal.acceptances.acceptedOn", { version: item.version, date: formatLongDate(item.accepted_at) })}
                      </p>
                    </div>
                    {known && (
                      <Button asChild variant="outline" size="sm">
                        <Link to={LEGAL_PATHS[item.document]} aria-label={t("legal.acceptances.readAria", { document: label })}>
                          {t("legal.acceptances.read")}
                        </Link>
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {acceptances.length > 0 && query.data && !query.data.up_to_date && (
            <p role="status" className="rounded-xl bg-muted p-3 text-sm text-foreground">{t("legal.acceptances.outdated")}</p>
          )}
        </>
      )}
    </section>
  );
}

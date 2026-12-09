import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Download } from "lucide-react";
import { toast } from "sonner";
import type { Currency, FinanceExportKind, FinanceGroupBy } from "@/api/types";
import { BackofficeNav } from "@/components/backoffice/BackofficeNav";
import { FinanceChart } from "@/components/backoffice/FinanceChart";
import { AccessDenied, ErrorState, OfflineBanner, PageHeader } from "@/components/common";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useFinanceDashboard } from "@/hooks/use-backoffice";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { STEP_UP_CANCELLED, useStepUp } from "@/hooks/use-step-up";
import { useAuth } from "@/contexts/AuthContext";
import { canExportFinance } from "@/lib/staff";
import { describeApiError } from "@/lib/api-errors";
import { defaultFinanceRange, downloadFinanceCsv, validateFinanceRange } from "@/lib/backoffice";
import { httpStatus } from "@/lib/errors";
import { formatPrice } from "@/lib/format";

const KINDS: FinanceExportKind[] = ["payments", "refunds", "cases"];
const CURRENCIES: Currency[] = ["USD", "CDF"];

const Card = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <section className="space-y-3 rounded-2xl border bg-card p-4">
    <h2 className="font-semibold">{title}</h2>
    {children}
  </section>
);

/** Tableau de bord finance (lecture seule, sans donnée personnelle) ; export CSV protégé par la seconde authentification. */
const BackofficeFinance = () => {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { user } = useAuth();
  const mayExport = canExportFinance(user);
  const initial = defaultFinanceRange();
  const [from, setFrom] = useState(initial.from);
  const [to, setTo] = useState(initial.to);
  const [groupBy, setGroupBy] = useState<FinanceGroupBy>("day");
  const [applied, setApplied] = useState({ ...initial, groupBy: "day" as FinanceGroupBy });
  const rangeError = validateFinanceRange(from, to);
  const query = useFinanceDashboard(applied.from, applied.to, applied.groupBy);
  const { run, dialog } = useStepUp();
  const [exporting, setExporting] = useState<FinanceExportKind | null>(null);

  const exportCsv = async (kind: FinanceExportKind) => {
    setExporting(kind);
    try {
      await run(() => downloadFinanceCsv(kind, applied.from, applied.to));
    } catch (error) {
      if (error !== STEP_UP_CANCELLED) toast.error(describeApiError(error));
    } finally {
      setExporting(null);
    }
  };

  const data = query.data;
  const statuses = Object.entries(data?.payment_statuses ?? {});
  const refunds = Object.entries(data?.refund_statuses ?? {});

  return (
    <AccountShell className="space-y-6">
      <OfflineBanner />
      <PageHeader title={t("backoffice.finance.title")} description={t("backoffice.finance.description")} />
      <BackofficeNav />
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (!rangeError) setApplied({ from, to, groupBy });
        }}
      >
        <div className="space-y-1.5">
          <Label htmlFor="fin-from">{t("backoffice.finance.from")}</Label>
          <Input id="fin-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="fin-to">{t("backoffice.finance.to")}</Label>
          <Input id="fin-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="fin-group">{t("backoffice.finance.groupBy")}</Label>
          <select id="fin-group" value={groupBy} onChange={(e) => setGroupBy(e.target.value as FinanceGroupBy)} className="h-10 rounded-md border bg-background px-3 text-sm">
            <option value="day">{t("backoffice.finance.day")}</option>
            <option value="month">{t("backoffice.finance.month")}</option>
          </select>
        </div>
        <Button type="submit" disabled={!!rangeError}>{t("backoffice.finance.apply")}</Button>
        {rangeError && <p role="alert" className="w-full text-sm text-destructive">{t(`backoffice.finance.range.${rangeError}`)}</p>}
      </form>

      {query.isLoading ? (
        <div className="space-y-3" aria-busy="true">
          <Skeleton className="h-32 rounded-2xl" />
          <Skeleton className="h-56 rounded-2xl" />
        </div>
      ) : httpStatus(query.error) === 403 || httpStatus(query.error) === 401 ? (
        <AccessDenied description={t("backoffice.denied")} />
      ) : query.isError ? (
        <ErrorState description={describeApiError(query.error)} onRetry={() => query.refetch()} isRetrying={query.isFetching} />
      ) : (
        data && (
          <>
            <Card title={t("backoffice.finance.receipts")}>
              {data.receipts_by_purpose.length === 0 ? (
                <p className="text-sm text-muted-foreground">{t("backoffice.finance.empty")}</p>
              ) : (
                <ul className="grid gap-3 sm:grid-cols-2">
                  {data.receipts_by_purpose.map((r) => (
                    <li key={`${r.purpose_type}-${r.currency}`} className="rounded-xl bg-muted p-3">
                      <p className="text-sm text-muted-foreground">{t(`backoffice.finance.purpose.${r.purpose_type}`, { defaultValue: r.purpose_type })} · {r.currency}</p>
                      <p className="text-xl font-semibold">{formatPrice(r.total_amount, r.currency)}</p>
                      <p className="text-xs text-muted-foreground">
                        {t("backoffice.finance.paymentsCount", { count: r.count })} · {t("backoffice.finance.fees", { amount: formatPrice(r.provider_fee, r.currency) })}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title={t("backoffice.finance.series")}>
              {CURRENCIES.map((currency) => {
                const points = data.receipts_series.filter((p) => p.currency === currency);
                return points.length ? <FinanceChart key={currency} currency={currency} points={points} /> : null;
              })}
              {data.receipts_series.length === 0 && <p className="text-sm text-muted-foreground">{t("backoffice.finance.empty")}</p>}
            </Card>
            <div className="grid gap-4 md:grid-cols-2">
              <Card title={t("backoffice.finance.paymentStatuses")}>
                <dl className="space-y-1 text-sm">
                  {statuses.map(([status, n]) => (
                    <div key={status} className="flex justify-between"><dt>{t(`backoffice.finance.status.${status}`, { defaultValue: t("backoffice.finance.status.unknown", { status }) })}</dt><dd>{n}</dd></div>
                  ))}
                </dl>
              </Card>
              <Card title={t("backoffice.finance.refundStatuses")}>
                <dl className="space-y-1 text-sm">
                  {refunds.map(([status, v]) => (
                    <div key={status} className="flex justify-between"><dt>{t(`backoffice.finance.status.${status}`, { defaultValue: t("backoffice.finance.status.unknown", { status }) })}</dt><dd>{v.count}</dd></div>
                  ))}
                </dl>
              </Card>
            </div>
            <Card title={t("backoffice.finance.reconciliation")}>
              <p className="text-sm">{t("backoffice.finance.toReconcile", { count: data.reconciliation.payments_to_reconcile })}</p>
              <p className="text-sm font-medium">{t("backoffice.finance.openCases", { count: data.reconciliation.open_cases_total })}</p>
              <ul className="text-sm text-muted-foreground">
                {Object.entries(data.reconciliation.open_cases_by_type).map(([type, n]) => (
                  <li key={type}>{t(`backoffice.finance.caseType.${type}`, { defaultValue: type })} : {n}</li>
                ))}
              </ul>
            </Card>
            {mayExport && (
            <Card title={t("backoffice.finance.export")}>
              <p className="text-sm text-muted-foreground">{t("backoffice.finance.exportHint")}</p>
              <div className="flex flex-wrap gap-2">
                {KINDS.map((kind) => (
                  <Button key={kind} variant="outline" disabled={!online || exporting !== null} onClick={() => void exportCsv(kind)}>
                    <Download className="mr-2 h-4 w-4" aria-hidden />
                    {t(`backoffice.finance.kind.${kind}`)}
                  </Button>
                ))}
              </div>
            </Card>
            )}
          </>
        )
      )}
      {dialog}
    </AccountShell>
  );
};

export default BackofficeFinance;

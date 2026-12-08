import { useTranslation } from "react-i18next";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Currency, FinanceSeriesPoint } from "@/api/types";
import { formatPrice } from "@/lib/format";

/** Courbe des encaissements d'une devise, avec son tableau équivalent (accessibilité). */
export function FinanceChart({ currency, points }: { currency: Currency; points: FinanceSeriesPoint[] }) {
  const { t } = useTranslation();
  const data = points.map((p) => ({ period: p.period, total: Number.parseFloat(p.total_amount) || 0, count: p.count }));
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">{t("backoffice.finance.seriesTitle", { currency })}</h3>
      <div role="img" aria-label={t("backoffice.finance.chartAria", { currency })} className="h-52">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 6, right: 8, left: -8, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="hsl(var(--border))" strokeOpacity={0.7} />
            <XAxis dataKey="period" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} minTickGap={24} />
            <YAxis tickLine={false} axisLine={false} width={48} tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
            <Tooltip formatter={(value: number) => [formatPrice(value, currency), t("backoffice.finance.total")]} />
            <Line type="monotone" dataKey="total" stroke="hsl(var(--primary))" strokeWidth={2} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer text-primary">{t("backoffice.finance.showTable")}</summary>
        <table className="mt-2 w-full text-left">
          <caption className="sr-only">{t("backoffice.finance.seriesTitle", { currency })}</caption>
          <thead>
            <tr>
              <th scope="col">{t("backoffice.finance.period")}</th>
              <th scope="col">{t("backoffice.finance.count")}</th>
              <th scope="col">{t("backoffice.finance.total")}</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.period}>
                <th scope="row" className="font-normal">{p.period}</th>
                <td>{p.count}</td>
                <td>{formatPrice(p.total_amount, currency)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

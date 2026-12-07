import { useTranslation } from "react-i18next";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { formatExact, formatStatsDay } from "@/lib/stats";

export interface ChartColumn {
  key: string;
  label: string;
}

interface StatsChartProps {
  rows: ({ date: string } & Record<string, number | string>)[];
  /** Colonnes du tableau (toutes les valeurs). */
  columns: ChartColumn[];
  /** Colonnes tracées (une ou deux). */
  plotted: string[];
  /** Nom de l'ensemble, pour la légende du tableau. */
  title: string;
}

const STROKES = ["hsl(var(--primary))", "hsl(var(--sun))"];
const DASHES = [undefined, "5 4"];

/**
 * Courbe jour par jour avec son équivalent accessible : un tableau (dans un `details`, lisible par les lecteurs d'écran).
 * Le graphique lui-même est décrit par `role="img"` ; les valeurs précises sont dans le tableau.
 */
export function StatsChart({ rows, columns, plotted, title }: StatsChartProps) {
  const { t } = useTranslation();
  const labelOf = (key: string) => columns.find((column) => column.key === key)?.label ?? key;
  const data = rows.map((row) => ({ ...row, day: formatStatsDay(row.date) }));

  return (
    <div>
      <div role="img" aria-label={t("statsPage.chart.ariaLabel", { metrics: plotted.map(labelOf).join(", ") })} className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 6, right: 8, left: -16, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="hsl(var(--border))" strokeOpacity={0.7} />
            <XAxis dataKey="day" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} minTickGap={24} />
            <YAxis allowDecimals={false} tickLine={false} axisLine={false} width={40} tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
            <Tooltip
              contentStyle={{
                background: "hsl(var(--popover))",
                border: "1px solid hsl(var(--border))",
                borderRadius: 12,
                color: "hsl(var(--popover-foreground))",
                fontSize: 13,
              }}
              formatter={(value: number, name: string) => [formatExact(value), labelOf(name)]}
            />
            {plotted.length > 1 && <Legend formatter={(value: string) => labelOf(value)} />}
            {plotted.map((key, index) => (
              <Line
                key={key}
                type="monotone"
                dataKey={key}
                stroke={STROKES[index % STROKES.length]}
                strokeDasharray={DASHES[index % DASHES.length]}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>

      <details className="mt-3">
        <summary className="cursor-pointer text-xs font-semibold text-primary hover:underline">{t("statsPage.chart.showTable")}</summary>
        <div className="mt-3 max-h-64 overflow-auto rounded-xl border">
          <table className="w-full text-sm">
            <caption className="sr-only">{t("statsPage.chart.caption", { title })}</caption>
            <thead className="sticky top-0 bg-muted text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-semibold">
                  {t("statsPage.chart.day")}
                </th>
                {columns.map((column) => (
                  <th key={column.key} scope="col" className="px-3 py-2 text-right font-semibold">
                    {column.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...rows].reverse().map((row) => (
                <tr key={row.date} className="border-t">
                  <th scope="row" className="px-3 py-1.5 text-left font-normal">
                    {formatStatsDay(row.date, true)}
                  </th>
                  {columns.map((column) => (
                    <td key={column.key} className="px-3 py-1.5 text-right tabular-nums">
                      {formatExact(Number(row[column.key]))}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

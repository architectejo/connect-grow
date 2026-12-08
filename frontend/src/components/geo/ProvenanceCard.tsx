import { useTranslation } from "react-i18next";
import { MapPinned } from "lucide-react";
import type { GeoTargetKind, Uuid } from "@/api/types";
import { ErrorState } from "@/components/common";
import { Skeleton } from "@/components/ui/skeleton";
import { useGeoProvenance } from "@/hooks/use-geo";
import { useCities } from "@/hooks/use-marketplace";
import { httpStatus } from "@/lib/errors";
import { provenanceRows, type ProvenanceRow } from "@/lib/geo";

function ZoneList({ title, rows }: { title: string; rows: ProvenanceRow[] }) {
  const { t } = useTranslation();
  if (rows.length === 0) return null;
  return (
    <div>
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul className="mt-2 divide-y rounded-xl border">
        {rows.map((row) => (
          <li key={row.id} className="flex items-center justify-between gap-2 p-3 text-sm">
            <span className="min-w-0 truncate">{row.label}</span>
            <span className="shrink-0 font-semibold tabular-nums">{t("geo.provenance.visitors", { count: row.count })}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Provenance des visiteurs : les zones sous le seuil ne sont jamais listées, seul leur nombre est indiqué. */
export function ProvenanceCard({ kind, id }: { kind: GeoTargetKind; id: Uuid | undefined }) {
  const { t } = useTranslation();
  const query = useGeoProvenance(kind, id);
  const { data: cities = [] } = useCities();
  const data = query.data;
  const rows = data ? provenanceRows(data, cities) : null;
  const denied = query.isError && httpStatus(query.error) === 403;

  return (
    <section aria-labelledby={`provenance-${kind}`} className="space-y-3 rounded-2xl border bg-card p-4 shadow-soft sm:p-6">
      <div>
        <h2 id={`provenance-${kind}`} className="flex items-center gap-2 text-lg font-bold">
          <MapPinned className="h-5 w-5 text-primary" aria-hidden /> {t("geo.provenance.title")}
        </h2>
        <p className="text-sm text-muted-foreground">{t("geo.provenance.subtitle")}</p>
      </div>
      {query.isLoading ? (
        <Skeleton className="h-32 rounded-xl" />
      ) : denied ? (
        <p className="text-sm text-muted-foreground">{t("geo.provenance.denied")}</p>
      ) : query.isError ? (
        <ErrorState onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
      ) : rows ? (
        <>
          {rows.communes.length === 0 && rows.cities.length === 0 && <p className="text-sm text-muted-foreground">{t("geo.provenance.empty", { min: rows.minCount })}</p>}
          <ZoneList title={t("geo.provenance.byCommune")} rows={rows.communes} />
          <ZoneList title={t("geo.provenance.byCity")} rows={rows.cities} />
          {rows.hidden > 0 && <p className="text-sm text-muted-foreground">{t("geo.provenance.hidden", { count: rows.hidden, min: rows.minCount })}</p>}
        </>
      ) : null}
    </section>
  );
}

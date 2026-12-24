import apiClient from "@/api/client";
import type { StatsComparison, StatsDays, StatsOrganicPoint } from "@/api/types";
import { apiErrorCode, httpStatus } from "@/lib/errors";

// Statistiques de visibilité (DEMO-G). Logique pure et export CSV ; aucune donnée de visiteur n'est manipulée (règle 10).

export const STATS_DAYS: readonly StatsDays[] = [7, 30, 90];
export const DEFAULT_STATS_DAYS: StatsDays = 30;

/** Période demandée dans l'adresse : toute valeur hors 7, 30, 90 revient à 30 (le serveur répond 400 sinon). */
export function parseStatsDays(raw: string | null | undefined): StatsDays {
  const value = Number(raw);
  return (STATS_DAYS as readonly number[]).includes(value) ? (value as StatsDays) : DEFAULT_STATS_DAYS;
}

export type OrganicMetric = "views" | "contacts" | "shares" | "favorites" | "new_followers";
export const ORGANIC_METRICS: readonly OrganicMetric[] = ["views", "contacts", "shares", "favorites", "new_followers"];

/** Métriques présentes dans une série (`new_followers` est absent pour un contexte personnel et pour une offre). */
export function availableMetrics(series: StatsOrganicPoint[], totals: Partial<Record<OrganicMetric, unknown>>): OrganicMetric[] {
  return ORGANIC_METRICS.filter((metric) => totals[metric] !== undefined && (series.length === 0 || series[0][metric] !== undefined));
}

export type ChangeKind = "up" | "down" | "flat" | "new" | "none";

/**
 * Évolution face à la période précédente. `change_percent` est `null` quand la période précédente vaut 0 :
 * « nouveau » si la période actuelle a de l'activité, sinon « aucune donnée » (jamais un pourcentage inventé).
 */
export function changeKind(comparison: StatsComparison): ChangeKind {
  if (comparison.change_percent === null) return comparison.current > 0 ? "new" : "none";
  if (comparison.change_percent > 0) return "up";
  if (comparison.change_percent < 0) return "down";
  return "flat";
}

/** Total d'une série, pour détecter l'état vide (aucune activité sur la période). */
export function sumOf<T extends object>(series: T[], key: keyof T): number {
  return series.reduce((sum, point) => sum + (Number(point[key]) || 0), 0);
}

export const hasAnyActivity = (series: Record<string, unknown>[], keys: string[]) =>
  series.some((point) => keys.some((key) => Number(point[key]) > 0));

// --- Export CSV (contrat §5) ---

export type ExportFailure = "plan" | "forbidden" | "rateLimited" | "network" | "other";

/** Lit le code d'erreur d'un corps blob (la réponse d'erreur d'un téléchargement arrive en blob). */
async function blobText(blob: Blob): Promise<string> {
  if (typeof blob.text === "function") return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

export async function classifyExportError(error: unknown): Promise<ExportFailure> {
  const status = httpStatus(error);
  if (status === undefined) return "network";
  if (status === 429) return "rateLimited";
  if (status === 403) {
    let code = apiErrorCode(error);
    const data = (error as { response?: { data?: unknown } }).response?.data;
    if (!code && typeof Blob !== "undefined" && data instanceof Blob) {
      try {
        code = (JSON.parse(await blobText(data)) as { code?: string }).code;
      } catch {
        code = undefined;
      }
    }
    return code === "plan_required" ? "plan" : "forbidden";
  }
  return "other";
}

/** Nom de fichier annoncé par le serveur (`Content-Disposition`), ou le nom de repli. */
export function filenameFromDisposition(header: unknown, fallback: string): string {
  if (typeof header !== "string") return fallback;
  const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(header);
  const name = match?.[1]?.trim();
  if (!name) return fallback;
  try {
    const decoded = decodeURIComponent(name);
    return /^[\w.\- ]+$/.test(decoded) ? decoded : fallback;
  } catch {
    return fallback;
  }
}

/** Télécharge un CSV avec le client authentifié, puis le propose à l'enregistrement. L'URL d'objet est révoquée aussitôt.
 * `application/json` est obligatoire dans `Accept` : DRF n'a pas de rendu CSV et répondrait 406 avant la vue. */
export async function downloadStatsCsv(path: string, params: Record<string, unknown> | undefined, fallbackName: string): Promise<void> {
  const response = await apiClient.get<Blob>(path, { params, responseType: "blob", headers: { Accept: "text/csv, application/json" } });
  const blob = response.data instanceof Blob ? response.data : new Blob([response.data as BlobPart], { type: "text/csv;charset=utf-8" });
  const filename = filenameFromDisposition((response.headers as Record<string, unknown> | undefined)?.["content-disposition"], fallbackName);
  const objectUrl = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
  }
}

// --- Affichage ---

const exactFormatter = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 });
const percentFormatter = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

/** Nombre exact (« 1 240 ») : un tableau de bord de chiffres ne doit pas arrondir. */
export const formatExact = (value: number | null | undefined): string => (value === null || value === undefined ? "—" : exactFormatter.format(value));
export const formatPercent = (value: number): string => percentFormatter.format(value);

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** « 2026-12-07 » → « 07/12 » (axe) ou « 07/12/2026 » (tableau), sans passer par un fuseau. */
export function formatStatsDay(date: string, withYear = false): string {
  const match = DAY.exec(date);
  if (!match) return date;
  return withYear ? `${match[3]}/${match[2]}/${match[1]}` : `${match[3]}/${match[2]}`;
}

/** Taux de clic en pourcentage (une décimale), ou null sans affichage. */
export function clickRate(impressions: number, clicks: number): number | null {
  return impressions > 0 ? Math.round((clicks / impressions) * 1000) / 10 : null;
}

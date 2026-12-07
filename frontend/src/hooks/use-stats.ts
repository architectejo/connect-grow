import { useMutation, useQuery } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { ContextStats, OfferStats, PromotionStats, StatsDays, Uuid } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { shouldRetryQuery } from "@/lib/errors";
import { classifyExportError, downloadStatsCsv, type ExportFailure } from "@/lib/stats";

/** Statistiques : toujours lues au réseau (jamais en cache hors ligne), réinitialisées au changement de profil pour `context`. */
export const statsKeys = {
  context: (contextId: string, days: StatsDays) => ["stats", "context", contextId, days] as const,
  offer: (id: Uuid, days: StatsDays) => ["stats", "offer", id, days] as const,
  promotion: (id: Uuid) => ["stats", "promotion", id] as const,
};

const STALE_MS = 30 * 1000;

/** Profil actif (en-tête `X-Context` ajouté par le client) : séries, abonnés, top 5 des offres. */
export function useContextStats(days: StatsDays, enabled = true) {
  const { isAuthenticated } = useAuth();
  const { active } = useActiveContext();
  return useQuery({
    queryKey: statsKeys.context(`${active.type}:${active.id}`, days),
    queryFn: async () => (await apiClient.get<ContextStats>("stats/context/", { params: { days } })).data,
    enabled: enabled && isAuthenticated,
    staleTime: STALE_MS,
    retry: shouldRetryQuery,
  });
}

/** Offre : le serveur déduit le profil propriétaire de l'offre, l'en-tête n'est pas envoyé. */
export function useOfferStats(id: Uuid | undefined, days: StatsDays) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: statsKeys.offer(id ?? "", days),
    queryFn: async () => (await apiClient.get<OfferStats>(`stats/offers/${id}/`, { params: { days } })).data,
    enabled: !!id && isAuthenticated,
    staleTime: STALE_MS,
    retry: shouldRetryQuery,
  });
}

/** Promotion : pas de `days`, la période est la période payée. */
export function usePromotionStats(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: statsKeys.promotion(id ?? ""),
    queryFn: async () => (await apiClient.get<PromotionStats>(`stats/promotions/${id}/`)).data,
    enabled: !!id && isAuthenticated,
    staleTime: STALE_MS,
    retry: shouldRetryQuery,
  });
}

export class StatsExportError extends Error {
  constructor(public readonly kind: ExportFailure) {
    super(kind);
    this.name = "StatsExportError";
  }
}

export interface StatsExportRequest {
  /** Chemin relatif, avec le suffixe `export/`. */
  path: string;
  days?: StatsDays;
  fallbackName: string;
}

/** Export CSV : téléchargement avec le jeton, jamais relancé automatiquement (60 par heure et par compte). */
export function useStatsExport() {
  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async ({ path, days, fallbackName }: StatsExportRequest) => {
      try {
        await downloadStatsCsv(path, days ? { days } : undefined, fallbackName);
      } catch (error) {
        throw new StatsExportError(await classifyExportError(error));
      }
    },
  });
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { GeoConsent, GeoProvenance, GeoTargetKind, Uuid } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { shouldRetryQuery } from "@/lib/errors";

// Aucune de ces réponses n'est mise en cache hors ligne (les requêtes authentifiées sont exclues du cache du service worker).
export const geoKeys = {
  consent: ["geo", "consent"] as const,
  provenance: (kind: GeoTargetKind, id: Uuid) => ["geo", "provenance", kind, id] as const,
};

export const fetchGeoConsent = async () => (await apiClient.get<GeoConsent>("geo/consent/")).data;

/** Consentement du compte à la géolocalisation (GET geo/consent/). Désactivé pour un visiteur anonyme (401). */
export function useGeoConsent() {
  const { isAuthenticated } = useAuth();
  return useQuery({ queryKey: geoKeys.consent, queryFn: fetchGeoConsent, enabled: isAuthenticated, retry: shouldRetryQuery });
}

/** PUT geo/consent/ : le retrait supprime aussi les empreintes de provenance du compte (côté serveur). */
export function useSetGeoConsent() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (granted: boolean) => (await apiClient.put<GeoConsent>("geo/consent/", { granted })).data,
    onSuccess: (data) => queryClient.setQueryData(geoKeys.consent, data),
  });
}

/** PUT geo/points/<kind>/<id>/ : le serveur ramène la position à une cellule d'environ 500 m avant l'écriture. */
export function useSetGeoPoint(kind: GeoTargetKind, id: Uuid) {
  return useMutation({
    mutationFn: async (position: { lat: number; lng: number }) => {
      await apiClient.put(`geo/points/${kind}/${id}/`, position);
    },
  });
}

export function useClearGeoPoint(kind: GeoTargetKind, id: Uuid) {
  return useMutation({
    mutationFn: async () => {
      await apiClient.delete(`geo/points/${kind}/${id}/`);
    },
  });
}

/** Provenance agrégée des visiteurs (zones sous le seuil omises par le serveur). */
export function useGeoProvenance(kind: GeoTargetKind, id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: geoKeys.provenance(kind, id ?? ""),
    queryFn: async () => (await apiClient.get<GeoProvenance>(`geo/provenance/${kind}/${id}/`)).data,
    enabled: !!id && isAuthenticated,
    staleTime: 30 * 1000,
    retry: shouldRetryQuery,
  });
}

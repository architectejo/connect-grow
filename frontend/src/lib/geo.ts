import type { City, GeoProvenance } from "@/api/types";
import i18n from "@/i18n";
import { apiErrorCode, httpStatus } from "@/lib/errors";

// Contrat L1-10 : le serveur applique ces valeurs (défaut 10 km, plafond 50 km) ; elles servent seulement à présenter le sélecteur.
export const GEO_DEFAULT_RADIUS_KM = 10;
export const GEO_MAX_RADIUS_KM = 50;
export const GEO_RADIUS_OPTIONS = [1, 2, 5, 10, 25, 50] as const;

export type GeoErrorKind = "consent_required" | "near_required" | "invalid_coordinates" | "invalid_radius";

/** Erreur « près de moi » renvoyée par le serveur (403 geo_consent_required, 400 near_required…), sinon null. */
export function geoErrorKind(error: unknown): GeoErrorKind | null {
  const code = apiErrorCode(error);
  const status = httpStatus(error);
  if (status === 403 && code === "geo_consent_required") return "consent_required";
  if (status === 400 && (code === "near_required" || code === "invalid_coordinates" || code === "invalid_radius")) return code;
  return null;
}

/** `lat,lng` envoyé dans `near`. 4 décimales (~11 m) : la position n'est ni stockée ni journalisée par le serveur. */
export const formatNear = (lat: number, lng: number) => `${lat.toFixed(4)},${lng.toFixed(4)}`;

export type PositionFailure = "denied" | "unavailable" | "timeout" | "unsupported";

export class GeoPositionError extends Error {
  constructor(public reason: PositionFailure) {
    super(reason);
  }
}

/** Position du navigateur, lue à la demande de l'utilisateur seulement. */
export function getBrowserPosition(): Promise<{ lat: number; lng: number }> {
  return new Promise((resolve, reject) => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      reject(new GeoPositionError("unsupported"));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) => resolve({ lat: position.coords.latitude, lng: position.coords.longitude }),
      (error) => reject(new GeoPositionError(error.code === 1 ? "denied" : error.code === 3 ? "timeout" : "unavailable")),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
    );
  });
}

/** « 2,5 km » (arrondi à 0,5 km par le serveur) ; moins de 0,5 km : « moins de 500 m ». */
export function formatDistanceKm(km: number): string {
  if (km <= 0) return i18n.t("geo.distanceUnder");
  const value = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 }).format(km);
  return i18n.t("geo.distance", { value });
}

export interface ProvenanceRow {
  id: string;
  label: string;
  count: number;
}

const byCount = (a: ProvenanceRow, b: ProvenanceRow) => b.count - a.count || a.label.localeCompare(b.label, "fr");

/** Résout les identifiants de zone avec le catalogue villes/communes ; seules les zones renvoyées par le serveur sont listées. */
export function provenanceRows(data: GeoProvenance, cities: City[]) {
  const unknown = i18n.t("geo.provenance.unknownZone");
  const communeLabel = (id: string) => {
    for (const city of cities) {
      const commune = city.communes.find((c) => c.id === id);
      if (commune) return `${commune.name} (${city.name})`;
    }
    return unknown;
  };
  const communes = (data.communes ?? []).map((z) => ({ id: z.commune_id, label: communeLabel(z.commune_id), count: z.count })).sort(byCount);
  const cityRows = (data.cities ?? []).map((z) => ({ id: z.city_id, label: cities.find((c) => c.id === z.city_id)?.name ?? unknown, count: z.count })).sort(byCount);
  return { communes, cities: cityRows, hidden: data.hidden_zones ?? 0, minCount: data.min_count ?? 0 };
}

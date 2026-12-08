import { useCallback, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { fetchGeoConsent, geoKeys, useSetGeoConsent } from "@/hooks/use-geo";
import { useAuth } from "@/contexts/AuthContext";
import { formatNear, GEO_DEFAULT_RADIUS_KM, getBrowserPosition, GeoPositionError, type PositionFailure } from "@/lib/geo";

export type NearMeIssue = PositionFailure | "login" | "consent_failed" | null;

/**
 * Filtre « Près de moi » : la position n'est lue qu'après un clic, gardée en mémoire seulement (ni URL, ni stockage).
 * Sans consentement, `consentOpen` ouvre le dialogue ; la position n'est lue qu'une fois le consentement enregistré.
 */
export function useNearMe() {
  const { isAuthenticated } = useAuth();
  const queryClient = useQueryClient();
  const setConsent = useSetGeoConsent();
  const [near, setNear] = useState<string | undefined>();
  const [radiusKm, setRadiusKm] = useState<number>(GEO_DEFAULT_RADIUS_KM);
  const [locating, setLocating] = useState(false);
  const [issue, setIssue] = useState<NearMeIssue>(null);
  const [consentOpen, setConsentOpen] = useState(false);

  const locate = useCallback(async () => {
    setLocating(true);
    setIssue(null);
    try {
      const { lat, lng } = await getBrowserPosition();
      setNear(formatNear(lat, lng));
    } catch (error) {
      setIssue(error instanceof GeoPositionError ? error.reason : "unavailable");
    } finally {
      setLocating(false);
    }
  }, []);

  const activate = useCallback(async () => {
    if (!isAuthenticated) {
      setIssue("login");
      return;
    }
    setIssue(null);
    try {
      const consent = await queryClient.fetchQuery({ queryKey: geoKeys.consent, queryFn: fetchGeoConsent, staleTime: 0 });
      if (!consent.granted) {
        setConsentOpen(true);
        return;
      }
    } catch {
      setConsentOpen(true);
      return;
    }
    await locate();
  }, [isAuthenticated, queryClient, locate]);

  const acceptConsent = useCallback(async () => {
    try {
      await setConsent.mutateAsync(true);
    } catch {
      setIssue("consent_failed");
      return;
    }
    setConsentOpen(false);
    await locate();
  }, [setConsent, locate]);

  const clear = useCallback(() => {
    setNear(undefined);
    setIssue(null);
  }, []);

  return {
    near,
    radiusKm,
    setRadiusKm,
    locating,
    issue,
    consentOpen,
    consentPending: setConsent.isPending,
    openConsent: () => setConsentOpen(true),
    closeConsent: () => setConsentOpen(false),
    activate,
    acceptConsent,
    clear,
  };
}

export type NearMe = ReturnType<typeof useNearMe>;

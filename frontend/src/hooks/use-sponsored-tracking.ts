import { useCallback, useEffect, useRef } from "react";
import { sendSponsoredEvent } from "@/lib/sponsored-tracking";

/** Part de la carte qui doit être à l'écran pour compter un affichage (DEMO-G §6.2 : « réellement visible »). */
export const VISIBLE_RATIO = 0.5;

/**
 * Comptage d'une carte « Sponsorisé » : l'affichage part quand la carte est réellement visible (IntersectionObserver),
 * une seule fois par carte affichée ; le clic part à l'ouverture, après l'affichage, sans bloquer la navigation.
 * Sans IntersectionObserver, rien n'est compté (mieux vaut sous-compter que gonfler). Aucun identifiant ni stockage local.
 */
export function useSponsoredTracking(token: string | undefined) {
  const ref = useRef<HTMLElement | null>(null);
  const impressionSent = useRef(false);

  const sendImpression = useCallback(() => {
    if (!token || impressionSent.current) return;
    impressionSent.current = true;
    sendSponsoredEvent("impression", [token]);
  }, [token]);

  useEffect(() => {
    const node = ref.current;
    if (!token || !node || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting && entry.intersectionRatio >= VISIBLE_RATIO)) {
          sendImpression();
          observer.disconnect();
        }
      },
      { threshold: [VISIBLE_RATIO] },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [token, sendImpression]);

  const onOpen = useCallback(() => {
    if (!token) return;
    sendImpression(); // un clic exige un affichage préalable
    sendSponsoredEvent("click", [token]);
  }, [token, sendImpression]);

  return { ref, onOpen };
}

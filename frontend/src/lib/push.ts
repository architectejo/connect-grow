/** Utilitaires Web Push (L1-08). */

/** Clé VAPID base64url -> octets, attendus par `applicationServerKey`. */
export function urlBase64ToUint8Array(base64Url: string): Uint8Array {
  const padding = "=".repeat((4 - (base64Url.length % 4)) % 4);
  const base64 = (base64Url + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

export function isPushSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
  );
}

/** Durée maximale accordée au nettoyage push à la déconnexion (elle ne doit jamais être retardée davantage). */
export const PUSH_CLEANUP_TIMEOUT_MS = 2000;

async function currentSubscription(): Promise<PushSubscription | null> {
  if (!isPushSupported()) return null;
  // getRegistration() (et non `ready`) : ne reste jamais en attente s'il n'y a aucun service worker.
  const registration = await navigator.serviceWorker.getRegistration();
  return (await registration?.pushManager.getSubscription()) ?? null;
}

/**
 * Détache l'abonnement push de ce navigateur du compte qui se ferme (poste partagé).
 * - `revoke` fourni : lance la révocation serveur avec l'endpoint (erreurs ignorées), puis `unsubscribe()` sans l'attendre :
 *   en réseau lent, un onglet fermé aussitôt laisserait sinon l'appareil afficher les notifications du compte précédent.
 * - sans `revoke` (session déjà expirée) : `unsubscribe()` local seul.
 * Ne rejette jamais et rend la main au bout de PUSH_CLEANUP_TIMEOUT_MS au plus.
 */
export async function releasePushSubscription(revoke?: (endpoint: string) => Promise<unknown>): Promise<void> {
  const work = (async () => {
    try {
      const subscription = await currentSubscription();
      if (!subscription) return;
      // Serveur injoignable ou session invalide : on désabonne quand même le navigateur
      void revoke?.(subscription.endpoint).catch(() => undefined);
      await subscription.unsubscribe();
    } catch {
      /* jamais bloquant */
    }
  })();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, PUSH_CLEANUP_TIMEOUT_MS);
  });
  await Promise.race([work, timeout]);
  clearTimeout(timer);
}

export type PushPermission = "default" | "granted" | "denied";
export const currentPermission = (): PushPermission =>
  typeof Notification === "undefined" ? "default" : (Notification.permission as PushPermission);

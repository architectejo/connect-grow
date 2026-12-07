import { API_URL } from "@/config/env";

/**
 * Comptage des emplacements « Sponsorisé » (DEMO-G §6.2). Route publique : ni jeton d'authentification, ni cookie,
 * aucun identifiant de visiteur, rien en stockage local (règle 10). Toute erreur est ignorée : l'interface n'attend jamais la réponse.
 */
export type SponsoredEventType = "impression" | "click";

const MAX_TOKENS_PER_CALL = 20;

export function sendSponsoredEvent(type: SponsoredEventType, tokens: string[]): void {
  const unique = Array.from(new Set(tokens.filter(Boolean))).slice(0, MAX_TOKENS_PER_CALL);
  if (unique.length === 0 || typeof fetch !== "function") return;
  try {
    void fetch(`${API_URL}promotions/sponsored/events/`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type, tokens: unique }),
      keepalive: true,
      credentials: "omit",
    }).catch(() => undefined);
  } catch {
    // jamais d'erreur visible pour un comptage
  }
}

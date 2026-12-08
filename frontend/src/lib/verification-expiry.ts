/** Délai (en jours) avant l'expiration à partir duquel on prévient l'organisation. */
export const EXPIRING_SOON_DAYS = 30;

export type ExpiryState = "none" | "valid" | "soon" | "expired";

const DAY_MS = 24 * 60 * 60 * 1000;

/** État d'expiration d'un badge ou d'une pièce validée ; sans date, il n'expire pas. */
export function expiryState(expiresAt: string | null | undefined, now: Date = new Date()): ExpiryState {
  if (!expiresAt) return "none";
  const end = new Date(expiresAt).getTime();
  if (Number.isNaN(end)) return "none";
  const left = end - now.getTime();
  if (left <= 0) return "expired";
  return left <= EXPIRING_SOON_DAYS * DAY_MS ? "soon" : "valid";
}

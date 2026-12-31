import { useEffect, useState } from "react";

/** Heure de l'appareil, relue à intervalle régulier : un rechargement de données identiques ne provoque pas de rendu. */
export function useNow(intervalMs: number = 60_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
}

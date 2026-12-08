import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

interface Announcer {
  /** Annonce un texte aux lecteurs d'écran (région `aria-live` unique de la page d'organisation). */
  announce: (message: string) => void;
}

const NOOP: Announcer = { announce: () => undefined };
const AnnouncerContext = createContext<Announcer | null>(null);

/**
 * Région vivante unique d'une page d'organisation (spec L1-17 §13) : les bannières et les blocs d'état n'ont aucun rôle vivant,
 * les résultats d'actions (reprise d'activité, annulation de fermeture, équipe…) passent tous par cette seule région.
 */
export function OrganizationAnnouncerProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState("");
  const value = useMemo<Announcer>(() => ({ announce: setMessage }), []);
  return (
    <AnnouncerContext.Provider value={value}>
      {children}
      <div role="status" aria-live="polite" className="sr-only">
        {message}
      </div>
    </AnnouncerContext.Provider>
  );
}

/** Annonceur de la page d'organisation ; sans fournisseur (composant isolé), l'annonce est ignorée. */
export function useOrganizationAnnouncer(): Announcer {
  return useContext(AnnouncerContext) ?? NOOP;
}

/** Vrai si une région d'annonce de page est déjà montée (évite d'en monter une seconde). */
export function useHasOrganizationAnnouncer(): boolean {
  return useContext(AnnouncerContext) !== null;
}

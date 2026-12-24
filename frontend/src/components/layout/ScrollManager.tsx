import { useEffect, useRef } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

/**
 * Remonte en haut de page à chaque navigation, et descend jusqu'à l'ancre (#section) si l'URL en contient une.
 * Le retour arrière (POP) garde la position gérée par le navigateur ; un paramètre remplacé sur la même page
 * (onglet dans l'adresse) la garde aussi.
 */
export function ScrollManager() {
  const { pathname, hash } = useLocation();
  const navigationType = useNavigationType();
  const lastPathname = useRef<string>();

  useEffect(() => {
    const samePage = lastPathname.current === pathname;
    lastPathname.current = pathname;
    // Un fragment porteur de paramètres (`#token=…` d'une invitation) n'est pas une ancre : on ne le lit pas
    if (hash && !hash.includes("=")) {
      // Laisse la page cible se rendre avant de chercher l'ancre
      const timer = window.setTimeout(() => {
        let id: string;
        try {
          id = decodeURIComponent(hash.slice(1));
        } catch {
          return; // fragment mal encodé : aucune ancre
        }
        document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
      }, 50);
      return () => window.clearTimeout(timer);
    }
    if (navigationType === "POP" || (navigationType === "REPLACE" && samePage)) return;
    window.scrollTo(0, 0);
  }, [pathname, hash, navigationType]);

  return null;
}

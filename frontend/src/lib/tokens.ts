const ACCESS_KEY = "access_token";
const REFRESH_KEY = "refresh_token";

/** Événement émis quand la session expire et ne peut pas être rafraîchie. */
export const AUTH_EXPIRED_EVENT = "connecte:auth-expired";

/** Clé du brouillon d'annonce (PostEditor) : données de l'utilisateur, purgées à la déconnexion. */
export const POST_DRAFT_KEY = "connecte:post-draft";

/** Profil actif mémorisé (nom, type, identifiant, lié au compte) : purgé à la déconnexion. Aucune capacité, aucun contact. */
export const ACTIVE_CONTEXT_KEY = "connecte.activeContext.v1";

/** Cache PWA des contenus d'annonces : purgé à la déconnexion pour ne rien laisser d'une session précédente. */
export const API_CONTENT_CACHE = "api-annonces-v2";

/** Ancien cache des annonces (réponses contenant le téléphone des vendeurs) : purgé aussi, jamais réutilisé. */
const LEGACY_API_CONTENT_CACHE = "api-annonces";

/** Caches applicatifs pouvant contenir des données de la session (voir vite.config.ts) : tous purgés à la déconnexion. */
export const SESSION_CACHES = [API_CONTENT_CACHE, LEGACY_API_CONTENT_CACHE, "api-referentiels", "photos"] as const;

const purgeApiCaches = () => {
  try {
    if (typeof caches !== "undefined") SESSION_CACHES.forEach((name) => void caches.delete(name).catch(() => undefined));
  } catch {
    /* Cache API indisponible */
  }
};

const safeGet = (key: string) => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};

/**
 * Compte porteur d'un jeton (`user_id` du JWT) : null sans jeton, chaîne vide si le jeton est illisible.
 * La signature n'est pas vérifiée : cela ne sert qu'à comparer deux jetons, jamais à autoriser quoi que ce soit.
 */
export function tokenAccount(token: string | null | undefined): string | null {
  if (!token) return null;
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))) as { user_id?: unknown };
    return String(payload.user_id ?? "");
  } catch {
    return "";
  }
}

/** Deux jetons d'un même compte ? Un jeton illisible n'est celui de personne : dans le doute, ce sont deux comptes. */
export function sameAccount(a: string | null | undefined, b: string | null | undefined): boolean {
  const account = tokenAccount(a);
  return !!account && account === tokenAccount(b);
}

export const tokenStorage = {
  getAccess: () => safeGet(ACCESS_KEY),
  getRefresh: () => safeGet(REFRESH_KEY),
  set(access: string, refresh?: string) {
    try {
      localStorage.setItem(ACCESS_KEY, access);
      if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
    } catch {
      /* stockage indisponible (navigation privée) : la session reste en mémoire le temps de la page */
    }
  },
  clear() {
    try {
      localStorage.removeItem(ACCESS_KEY);
      localStorage.removeItem(REFRESH_KEY);
    } catch {
      /* rien à nettoyer */
    }
    tokenStorage.clearSessionData();
  },
  /** Restes de la session, sans toucher aux jetons : ils sont partagés par tous les onglets et peuvent être ceux d'un autre compte. */
  clearSessionData() {
    try {
      // Anciennes clés (héritage, plus écrites) : à retirer après quelques versions
      localStorage.removeItem("user_full_name");
      localStorage.removeItem("user_id");
      localStorage.removeItem(POST_DRAFT_KEY);
      localStorage.removeItem(ACTIVE_CONTEXT_KEY);
    } catch {
      /* rien à nettoyer */
    }
    purgeApiCaches();
  },
};

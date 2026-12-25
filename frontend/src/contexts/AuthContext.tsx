import { createContext, startTransition, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import apiClient, { refreshSession } from "@/api/client";
import i18n from "@/i18n";
import { httpStatus } from "@/lib/errors";
import type { User } from "@/api/types";
import { activeContextStore } from "@/lib/active-context";
import { clearInvitationToken } from "@/lib/invitation-token";
import { clearLegacyNotices } from "@/lib/legacy-notice";
import { releasePushSubscription } from "@/lib/push";
import { guestToken } from "@/lib/support";
import { AUTH_EXPIRED_EVENT, sameAccount, tokenStorage } from "@/lib/tokens";

/** Connexion par e-mail OU par téléphone au format +243XXXXXXXXX (CDC 3.1). */
export type LoginCredentials = { password: string } & ({ email: string; phone?: never } | { phone: string; email?: never });

interface AuthContextValue {
  user: User | null;
  isAuthenticated: boolean;
  /** Vrai tant que le profil d'un utilisateur connecté n'est pas chargé. */
  isLoading: boolean;
  login: (credentials: LoginCredentials) => Promise<User>;
  /** Ferme la session ici et révoque le refresh token côté serveur (`all` : tous les appareils). */
  logout: (options?: { all?: boolean }) => Promise<void>;
  /** Purge locale seule (sans appel serveur) : session déjà révoquée ou expirée. */
  endSession: () => void;
  refreshUser: () => Promise<unknown>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const ME_QUERY_KEY = ["accounts", "me"] as const;

/** « Tous les appareils » : attente maximale du serveur avant la purge locale (réseau faible). */
const LOGOUT_ALL_TIMEOUT_MS = 5000;

/** Un autre compte s'est-il connecté depuis ce jeton ? Un stockage vide n'est qu'une session fermée. */
const isAccountReplaced = (since: string | null) => {
  const current = tokenStorage.getAccess();
  return !!since && !!current && current !== since && !sameAccount(current, since);
};

const authHeader = (access: string | null) => (access ? { headers: { Authorization: `Bearer ${access}` } } : undefined);

/**
 * Révoque la session côté serveur. Les jetons sont lus au moment de l'appel (la purge locale suit) et l'en-tête est fixé ici.
 * - `logout/` n'a besoin que du refresh token : toute erreur est ignorée (la purge locale suffit).
 * - `logout-all/` exige un accès valide : sur 401, UN rafraîchissement puis UN rejeu. Renvoie false
 *   si les autres appareils n'ont pas pu être déconnectés, pour que l'appelant le dise à l'utilisateur.
 *   Après `signal` (attente dépassée, jetons purgés), plus rien n'est lancé : le jeton rangé serait celui d'un autre compte.
 */
async function requestServerLogout(all = false, signal?: AbortSignal): Promise<boolean> {
  const access = tokenStorage.getAccess();
  const refresh = tokenStorage.getRefresh();
  if (!all) {
    if (!refresh) return true;
    try {
      await apiClient.post("accounts/logout/", { refresh }, authHeader(access));
    } catch {
      /* session déjà invalide, 429 ou réseau coupé : la déconnexion locale suffit */
    }
    return true;
  }

  const send = (token: string) => apiClient.post("accounts/logout-all/", { refresh: tokenStorage.getRefresh() ?? refresh }, authHeader(token));
  try {
    await send(access ?? (await refreshSession()) ?? "");
    return true;
  } catch (error) {
    if (httpStatus(error) !== 401 || signal?.aborted) return false;
  }
  try {
    const fresh = await refreshSession();
    // Compte connecté entre-temps : avec son jeton, `logout-all/` fermerait ses appareils
    if (!fresh || signal?.aborted || !sameAccount(fresh, access)) return false;
    await send(fresh);
    return true;
  } catch {
    return false;
  }
}

const fetchMe = async () => (await apiClient.get<User>("accounts/me/")).data;

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [initialToken] = useState(() => tokenStorage.getAccess());
  const [hasToken, setHasToken] = useState(!!initialToken);
  // Jeton de la session affichée dans CET onglet. Le stockage, lui, est partagé : un autre onglet peut y ranger un autre compte.
  const tabToken = useRef(initialToken);
  const [isReplaced, setIsReplaced] = useState(false);
  const isReloading = useRef(false);

  const meQuery = useQuery({
    queryKey: ME_QUERY_KEY,
    queryFn: fetchMe,
    enabled: hasToken,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });

  // Oublie tout ce que la session a laissé dans cet onglet (brouillon, caches, codes, invitation), jetons exceptés :
  // communs à tous les onglets, ils peuvent déjà être ceux d'un autre compte.
  const forgetSession = useCallback(() => {
    tabToken.current = null;
    tokenStorage.clearSessionData();
    clearLegacyNotices();
    guestToken.clearAll();
    // Jeton d'invitation rangé dans l'onglet : jamais réutilisable par le compte suivant (L1-01-F2, audit S2).
    // Couvre la déconnexion, la session expirée et la déconnexion depuis un autre onglet.
    clearInvitationToken();
  }, []);

  // Referme la session dans cet onglet et vide le cache en mémoire : aucune donnée privée n'y survit.
  // L'appelant s'occupe de l'abonnement push (`releasePushSubscription`), avec ou sans appel au serveur.
  const closeTab = useCallback(() => {
    forgetSession();
    setHasToken(false);
    queryClient.clear();
  }, [forgetSession, queryClient]);

  // Purge locale complète, jetons compris : ferme la session dans tous les onglets. Sans appel serveur.
  const clearSession = useCallback(() => {
    void releasePushSubscription(); // pas d'appel API possible, mais le navigateur ne doit plus rien recevoir
    tokenStorage.clear();
    closeTab();
  }, [closeTab]);

  // Déconnexion voulue : les appels partent avec les jetons lus ici, puis on purge aussitôt, sans attendre le serveur.
  // Sinon, un onglet fermé dans la foulée laisserait la session ouverte à la personne suivante.
  const logout = useCallback(
    async (options?: { all?: boolean }) => {
      const purge = () => {
        tokenStorage.clear();
        // Même rendu que le changement de page demandé par l'appelant (transition du routeur) : sinon la page réservée,
        // encore affichée, renverrait d'abord vers la connexion.
        startTransition(closeTab);
      };
      // Appareil push : révoqué côté serveur et dans le navigateur (l'en-tête est fixé ici)
      const access = tokenStorage.getAccess();
      const pushCleanup = releasePushSubscription((endpoint) =>
        apiClient.delete("interactions/push/devices/", { data: { endpoint }, ...authHeader(access) }),
      );
      if (options?.all) {
        // Seul le serveur peut fermer les autres appareils : on l'attend, mais pas indéfiniment
        const late = new AbortController();
        let timer: ReturnType<typeof setTimeout> | undefined;
        const deadline = new Promise<boolean>((resolve) => {
          timer = setTimeout(() => {
            late.abort();
            resolve(false);
          }, LOGOUT_ALL_TIMEOUT_MS);
        });
        const [done] = await Promise.all([Promise.race([requestServerLogout(true, late.signal), deadline]), pushCleanup]);
        clearTimeout(timer);
        // Session fermée pendant l'attente, puis un autre compte connecté : la purge fermerait la sienne
        if (isAccountReplaced(access)) return;
        purge();
        if (!done) toast.error(i18n.t("auth.logoutAllFailed"));
        return;
      }
      void requestServerLogout(false);
      purge();
    },
    [closeTab],
  );

  // Démarrage sans session : un abonnement push resté dans le navigateur (session expirée, autre onglet) est retiré.
  useEffect(() => {
    if (!tokenStorage.getAccess()) void releasePushSubscription();
  }, []);

  // Session expirée (signalée par le client API). Sans session, rien à fermer : un refus tardif, après la déconnexion, ne
  // doit pas effacer ce que le visiteur a ouvert depuis (invitation, code de suivi).
  useEffect(() => {
    if (!hasToken) return;
    window.addEventListener(AUTH_EXPIRED_EVENT, clearSession);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, clearSession);
  }, [hasToken, clearSession]);

  // Session changée dans un autre onglet. Un onglet gelé ne reçoit l'événement `storage` qu'à son réveil, ou jamais :
  // on compare donc aussi au retour sur l'onglet et au retour depuis l'historique. Ici, les jetons ne sont que lus.
  useEffect(() => {
    const syncSession = () => {
      const current = tokenStorage.getAccess();
      const own = tabToken.current;
      if (current === own || isReloading.current) return; // un seul rechargement, même s'il tarde (réseau faible)
      if (!current) {
        // Déconnexion : même purge qu'ici
        void releasePushSubscription();
        return closeTab();
      }
      if (own && !sameAccount(current, own)) {
        // Un autre compte est connecté : rien de l'ancien ne doit rester, ni à l'écran ni en mémoire (saisies, profil,
        // connexions). Seul un rechargement le garantit ; l'écran est retiré avant, sinon une page avec une saisie en
        // cours pourrait proposer de rester. Pas de boucle : après le rechargement, l'onglet part du jeton courant.
        isReloading.current = true;
        guestToken.clearAll();
        clearInvitationToken();
        flushSync(() => setIsReplaced(true));
        window.location.reload();
        return;
      }
      // Connexion depuis un onglet de visiteur, ou jeton du même compte renouvelé (rien ne change à l'écran)
      tabToken.current = current;
      setHasToken(true);
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === "access_token" || event.key === null) syncSession();
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") syncSession();
    };
    window.addEventListener("storage", onStorage);
    window.addEventListener("pageshow", syncSession);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener("pageshow", syncSession);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [closeTab]);

  const login = useCallback(
    async (credentials: LoginCredentials) => {
      const { data } = await apiClient.post("accounts/login/", credentials);
      // Connexion par-dessus la session d'un autre compte (mot de passe réinitialisé sur un appareil partagé) :
      // tout ce qui restait de lui est oublié. Un visiteur ou le même compte garde son invitation en attente.
      const previous = tabToken.current ?? tokenStorage.getAccess();
      const isOtherAccount = !!previous && !sameAccount(previous, data.access);
      if (isOtherAccount) {
        void releasePushSubscription();
        forgetSession();
        activeContextStore.reset();
      }
      tokenStorage.set(data.access, data.refresh);
      tabToken.current = tokenStorage.getAccess();
      setHasToken(true);
      // `clear()` laisserait leurs données aux écrans déjà affichés : ici, elles sont effacées puis redemandées
      if (isOtherAccount) void queryClient.resetQueries();
      return queryClient.fetchQuery({ queryKey: ME_QUERY_KEY, queryFn: fetchMe });
    },
    [forgetSession, queryClient],
  );

  const { data: user, isPending, refetch } = meQuery;

  const value = useMemo<AuthContextValue>(
    () => ({
      user: user ?? null,
      isAuthenticated: hasToken,
      isLoading: hasToken && isPending,
      login,
      logout,
      endSession: clearSession,
      refreshUser: refetch,
    }),
    [user, hasToken, isPending, login, logout, clearSession, refetch],
  );

  return (
    <AuthContext.Provider value={value}>
      {isReplaced ? (
        <p role="status" className="flex min-h-screen items-center justify-center p-6 text-center">
          {i18n.t("auth.accountReplaced")}
        </p>
      ) : (
        children
      )}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth doit être utilisé dans un AuthProvider");
  return context;
}

import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import axios, { type AxiosAdapter, type InternalAxiosRequestConfig } from "axios";
import { MemoryRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import apiClient, { resetRefreshState } from "@/api/client";
import { POST_DRAFT_KEY } from "@/lib/tokens";
import { AUTH_EXPIRED_EVENT, tokenAccount, tokenStorage } from "@/lib/tokens";
import { guestToken } from "@/lib/support";
import { readInvitationToken, storeInvitationToken } from "@/lib/invitation-token";
import { activeContextStore } from "@/lib/active-context";
import { jwt } from "@/test/jwt";
import { AuthProvider, useAuth } from "./AuthContext";

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <AuthProvider>{children}</AuthProvider>
  </QueryClientProvider>
);

vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

describe("déconnexion", () => {
  beforeEach(() => {
    localStorage.clear();
    resetRefreshState();
    vi.mocked(toast.error).mockClear();
    tokenStorage.set("acces-1", "refresh-1");
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { id: "u-1", full_name: "Test" } });
  });
  afterEach(() => vi.restoreAllMocks());

  it("appelle accounts/logout/ avec le refresh token, puis purge la session", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    await act(async () => result.current.logout());

    expect(post).toHaveBeenCalledWith("accounts/logout/", { refresh: "refresh-1" }, { headers: { Authorization: "Bearer acces-1" } });
    expect(tokenStorage.getAccess()).toBeNull();
    expect(tokenStorage.getRefresh()).toBeNull();
    expect(result.current.isAuthenticated).toBe(false);
  });

  it("déconnecte tous les appareils sur demande", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    await act(async () => result.current.logout({ all: true }));

    expect(post).toHaveBeenCalledWith("accounts/logout-all/", { refresh: "refresh-1" }, expect.anything());
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("logout-all : sur 401, un seul rafraîchissement puis un seul rejeu", async () => {
    tokenStorage.set(jwt("u-1", 1), "refresh-1");
    vi.spyOn(axios, "post").mockResolvedValue({ data: { access: jwt("u-1", 2), refresh: "refresh-2" } });
    const post = vi
      .spyOn(apiClient, "post")
      .mockRejectedValueOnce({ response: { status: 401 } })
      .mockResolvedValueOnce({ data: {} });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    await act(async () => result.current.logout({ all: true }));

    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledTimes(2);
    expect(post).toHaveBeenLastCalledWith("accounts/logout-all/", { refresh: "refresh-2" }, { headers: { Authorization: `Bearer ${jwt("u-1", 2)}` } });
    expect(toast.error).not.toHaveBeenCalled();
    expect(tokenStorage.getAccess()).toBeNull();
  });

  it("logout-all : si le rejeu échoue, prévient que seule la déconnexion locale a eu lieu", async () => {
    tokenStorage.set(jwt("u-1", 1), "refresh-1");
    vi.spyOn(axios, "post").mockResolvedValue({ data: { access: jwt("u-1", 2), refresh: "refresh-2" } });
    const post = vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 401 } });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    await act(async () => result.current.logout({ all: true }));

    expect(post).toHaveBeenCalledTimes(2); // jamais plus d'un rejeu
    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("Déconnexion locale uniquement"));
    expect(result.current.isAuthenticated).toBe(false);
  });

  it("logout-all : un refresh impossible est signalé, pas avalé", async () => {
    vi.spyOn(axios, "post").mockRejectedValue({ response: { status: 401 } });
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 401 } });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    await act(async () => result.current.logout({ all: true }));

    expect(toast.error).toHaveBeenCalledTimes(1);
  });

  it("endSession purge localement sans appeler le serveur", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    act(() => result.current.endSession());

    expect(post).not.toHaveBeenCalled();
    expect(result.current.isAuthenticated).toBe(false);
  });

  it("autre onglet : le jeton retiré déclenche la purge complète (brouillon, session)", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());
    localStorage.setItem(POST_DRAFT_KEY, "{}");

    localStorage.removeItem("access_token"); // fait par l'autre onglet
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: "access_token", newValue: null }));
    });

    await waitFor(() => expect(result.current.isAuthenticated).toBe(false));
    expect(result.current.user).toBeNull();
    expect(localStorage.getItem(POST_DRAFT_KEY)).toBeNull();
  });

  it("se déconnecte localement même si le serveur répond une erreur", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 429 } });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());

    await act(async () => result.current.logout());

    await waitFor(() => expect(result.current.isAuthenticated).toBe(false));
    expect(tokenStorage.getRefresh()).toBeNull();
  });

  it("logout-all : serveur muet, l'attente est bornée ; une réponse tardive ne lance plus rien au nom d'un compte", async () => {
    let answer!: (error: unknown) => void;
    vi.spyOn(apiClient, "post").mockReturnValue(new Promise((_, reject) => (answer = reject)) as never);
    const refresh = vi.spyOn(axios, "post").mockResolvedValue({ data: { access: "acces-2", refresh: "refresh-2" } });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());
    vi.useFakeTimers();
    try {
      act(() => void result.current.logout({ all: true }));
      await act(async () => void (await vi.advanceTimersByTimeAsync(5000)));
      expect([tokenStorage.getAccess(), tokenStorage.getRefresh()]).toEqual([null, null]);
      expect(result.current.isAuthenticated).toBe(false);
      expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("Déconnexion locale uniquement"));

      tokenStorage.set("acces-B", "refresh-B"); // la personne suivante s'est connectée
      answer({ response: { status: 401 } });
      await act(async () => void (await vi.advanceTimersByTimeAsync(100)));
      expect(refresh).not.toHaveBeenCalled();
      expect(tokenStorage.getRefresh()).toBe("refresh-B");
    } finally {
      vi.useRealTimers();
    }
  });

  it("depuis une page réservée : l'utilisateur arrive sur la page demandée, sans passer par la connexion", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const Reserved = () => {
      const { isAuthenticated, logout } = useAuth();
      const navigate = useNavigate();
      if (!isAuthenticated) return <Navigate to="/login" replace />;
      return <button onClick={() => { void logout(); navigate("/"); }}>quitter</button>;
    };
    render(
      <MemoryRouter initialEntries={["/settings"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Routes>
          <Route path="/settings" element={<Reserved />} />
          <Route path="/login" element={<p>connexion</p>} />
          <Route path="/" element={<p>accueil</p>} />
        </Routes>
      </MemoryRouter>,
      { wrapper },
    );
    fireEvent.click(screen.getByText("quitter"));
    expect(await screen.findByText("accueil")).toBeInTheDocument();
    expect(tokenStorage.getAccess()).toBeNull();
  });

  describe("appareil push à la déconnexion", () => {
    const install = (subscription: unknown) => {
      Object.defineProperty(window, "PushManager", { value: class {}, configurable: true });
      Object.defineProperty(window, "Notification", { value: class {}, configurable: true });
      Object.defineProperty(navigator, "serviceWorker", {
        configurable: true,
        value: { getRegistration: vi.fn().mockResolvedValue({ pushManager: { getSubscription: vi.fn().mockResolvedValue(subscription) } }) },
      });
    };
    afterEach(() => {
      Reflect.deleteProperty(navigator, "serviceWorker");
      Reflect.deleteProperty(window, "PushManager");
      Reflect.deleteProperty(window, "Notification");
    });

    it("supprime l'appareil côté serveur et désabonne le navigateur", async () => {
      const unsubscribe = vi.fn().mockResolvedValue(true);
      install({ endpoint: "https://push.example/a", unsubscribe });
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
      const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: {} });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());

      await act(async () => result.current.logout());

      expect(del).toHaveBeenCalledWith("interactions/push/devices/", {
        data: { endpoint: "https://push.example/a" },
        headers: { Authorization: "Bearer acces-1" },
      });
      expect(unsubscribe).toHaveBeenCalled();
      expect(tokenStorage.getAccess()).toBeNull();
    });

    it("jetons retirés aussitôt, sans attendre le serveur ; les deux appels partent avec les jetons capturés", async () => {
      const unsubscribe = vi.fn().mockResolvedValue(true);
      install({ endpoint: "https://push.example/a", unsubscribe });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());
      // Au niveau du réseau : l'intercepteur ne doit ni retirer ni remplacer l'en-tête, jetons déjà purgés
      const sent: unknown[] = [];
      const answers: (() => void)[] = [];
      const adapter = apiClient.defaults.adapter;
      apiClient.defaults.adapter = ((config: InternalAxiosRequestConfig) => {
        sent.push([config.url, config.headers.Authorization, JSON.parse(config.data as string), tokenStorage.getAccess()]);
        return new Promise((done) => answers.push(() => done({ data: {}, status: 200, statusText: "", headers: {}, config })));
      }) as AxiosAdapter;
      try {
        act(() => {
          void result.current.logout();
          expect([tokenStorage.getAccess(), tokenStorage.getRefresh()]).toEqual([null, null]);
        });
        expect(result.current.isAuthenticated).toBe(false);
        await waitFor(() => expect(sent).toHaveLength(2));
        expect(sent).toContainEqual(["accounts/logout/", "Bearer acces-1", { refresh: "refresh-1" }, null]);
        expect(sent).toContainEqual(["interactions/push/devices/", "Bearer acces-1", { endpoint: "https://push.example/a" }, null]);
        expect(unsubscribe).toHaveBeenCalledTimes(1); // sans attendre la réponse, qui n'est pas encore arrivée
        await act(async () => answers.forEach((answer) => answer()));
      } finally {
        apiClient.defaults.adapter = adapter;
      }
    });

    it("« Tout déconnecter » nettoie aussi l'appareil", async () => {
      const unsubscribe = vi.fn().mockResolvedValue(true);
      install({ endpoint: "e", unsubscribe });
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
      const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: {} });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());

      await act(async () => result.current.logout({ all: true }));

      expect(del).toHaveBeenCalledTimes(1);
      expect(unsubscribe).toHaveBeenCalled();
    });

    it("ignore l'échec du DELETE : la déconnexion aboutit", async () => {
      const unsubscribe = vi.fn().mockResolvedValue(true);
      install({ endpoint: "e", unsubscribe });
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
      vi.spyOn(apiClient, "delete").mockRejectedValue({ response: { status: 500 } });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());

      await act(async () => result.current.logout());

      expect(unsubscribe).toHaveBeenCalled();
      expect(result.current.isAuthenticated).toBe(false);
    });

    it("sans abonnement : aucun appel DELETE", async () => {
      install(null);
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
      const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: {} });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());

      await act(async () => result.current.logout());

      expect(del).not.toHaveBeenCalled();
      expect(result.current.isAuthenticated).toBe(false);
    });

    it("session expirée : désabonnement local sans appel API", async () => {
      const unsubscribe = vi.fn().mockResolvedValue(true);
      install({ endpoint: "e", unsubscribe });
      const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: {} });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());

      act(() => {
        window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      });

      await waitFor(() => expect(unsubscribe).toHaveBeenCalled());
      expect(del).not.toHaveBeenCalled();
    });

    it("démarrage non authentifié : désabonnement local", async () => {
      const unsubscribe = vi.fn().mockResolvedValue(true);
      install({ endpoint: "e", unsubscribe });
      tokenStorage.clear();
      renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(unsubscribe).toHaveBeenCalled());
    });
  });

  it("purge les codes de suivi invité du support à la déconnexion", async () => {
    guestToken.set("t-1", "code");
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
    const { result } = renderHook(() => useAuth(), { wrapper });
    await waitFor(() => expect(result.current.user).not.toBeNull());
    await act(async () => result.current.logout());
    expect(guestToken.get("t-1")).toBeNull();
  });

  describe("jeton d'invitation rangé dans l'onglet (L1-01-F2)", () => {
    const TOKEN = "tok_ABC-123_secretsecretsecretsecretsecret00";
    beforeEach(() => storeInvitationToken(TOKEN));

    it("effacé à la déconnexion volontaire", async () => {
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());
      expect(readInvitationToken()).toBe(TOKEN);
      await act(async () => result.current.logout());
      expect(readInvitationToken()).toBeNull();
    });

    it("effacé à l'expiration de la session : le compte suivant ne le retrouve pas", async () => {
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());
      act(() => {
        window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      });
      await waitFor(() => expect(result.current.isAuthenticated).toBe(false));
      expect(readInvitationToken()).toBeNull();
      expect(readInvitationToken("u-2")).toBeNull();
    });

    it("déjà déconnecté : un refus tardif (jeton périmé) n'efface pas l'invitation ouverte depuis", async () => {
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());
      await act(async () => result.current.logout());
      storeInvitationToken(TOKEN);
      act(() => {
        window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      });
      expect(readInvitationToken()).toBe(TOKEN);
    });

    it("effacé par une déconnexion depuis un autre onglet", async () => {
      const { result } = renderHook(() => useAuth(), { wrapper });
      await waitFor(() => expect(result.current.user).not.toBeNull());
      localStorage.removeItem("access_token");
      act(() => {
        window.dispatchEvent(new StorageEvent("storage", { key: "access_token", newValue: null }));
      });
      await waitFor(() => expect(result.current.isAuthenticated).toBe(false));
      expect(readInvitationToken()).toBeNull();
    });
  });
});

describe("un onglet, un compte (SEC-SESSION)", () => {
  const INVITATION = "tok_ABC-123_secretsecretsecretsecretsecret00";
  let reload: ReturnType<typeof vi.fn>;

  const start = async (access: string | null) => {
    if (access) tokenStorage.set(access, "refresh-1");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ownWrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <AuthProvider>
          {children}
          <p>écran du compte</p>
        </AuthProvider>
      </QueryClientProvider>
    );
    const hook = renderHook(() => useAuth(), { wrapper: ownWrapper });
    if (access) await waitFor(() => expect(hook.result.current.user).not.toBeNull());
    return { client, ...hook };
  };
  /** Les trois moments où un onglet peut découvrir que la session a changé ailleurs. */
  const wakeUps: [string, () => void][] = [
    ["storage", () => window.dispatchEvent(new StorageEvent("storage", { key: "access_token" }))],
    ["retour visible", () => document.dispatchEvent(new Event("visibilitychange"))],
    ["pageshow", () => window.dispatchEvent(new Event("pageshow"))],
  ];
  const wakeAll = () => act(() => wakeUps.forEach(([, wake]) => wake()));

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    activeContextStore._resetForTests();
    resetRefreshState();
    reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    // Le serveur répond selon le compte du jeton présenté
    vi.spyOn(apiClient, "get").mockImplementation(async () => {
      const account = tokenAccount(tokenStorage.getAccess()) || "inconnu";
      return { data: { id: account, full_name: account } };
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it.each(wakeUps)("%s : un autre compte est connecté, l'écran est retiré puis rechargé, sa session est intacte", async (_label, wake) => {
    await start(jwt("compte-A"));
    storeInvitationToken(INVITATION);
    guestToken.set("t-1", "code");
    // Onglet gelé : A s'est déconnecté et B connecté ailleurs avant que l'événement ne soit traité ici
    tokenStorage.set(jwt("compte-B"), "refresh-B");

    act(wake);

    expect(document.body).not.toHaveTextContent("écran du compte");
    expect(screen.getByRole("status")).toHaveTextContent("Un autre compte est connecté sur cet appareil. Rechargement…");
    // Rechargement lent (réseau faible) : les réveils suivants ne le relancent pas
    wakeAll();
    wakeAll();
    expect(reload).toHaveBeenCalledTimes(1);
    expect([tokenStorage.getAccess(), tokenStorage.getRefresh()]).toEqual([jwt("compte-B"), "refresh-B"]);
    expect(readInvitationToken()).toBeNull();
    expect(guestToken.get("t-1")).toBeNull();
  });

  it("rotation du jeton du même compte : ni rechargement ni perte de l'écran ou du cache", async () => {
    const { client, result } = await start(jwt("compte-A", 1));
    client.setQueryData(["saisie"], "en cours");
    for (const serial of [2, 3]) {
      tokenStorage.set(jwt("compte-A", serial), `refresh-${serial}`);
      wakeAll();
    }
    expect(reload).not.toHaveBeenCalled();
    expect(result.current.user?.id).toBe("compte-A");
    expect(client.getQueryData(["saisie"])).toBe("en cours");
    expect(document.body).toHaveTextContent("écran du compte");
  });

  it("après le rechargement, l'onglet appartient au nouveau compte : aucune boucle, même avec un jeton illisible", async () => {
    for (const access of [jwt("compte-B"), "illisible"]) {
      const { unmount } = await start(access);
      wakeAll();
      wakeAll();
      expect(reload).not.toHaveBeenCalled();
      unmount();
    }
  });

  it("jeton illisible remplacé par un autre jeton illisible : traité comme un autre compte", async () => {
    await start("illisible-1");
    tokenStorage.set("illisible-2", "refresh-2");
    wakeAll();
    expect(reload).toHaveBeenCalled();
  });

  it("session fermée ailleurs : l'onglet se ferme sans jamais effacer les jetons, partagés par tous les onglets", async () => {
    const { result } = await start(jwt("compte-A"));
    tokenStorage.clear();
    const clear = vi.spyOn(tokenStorage, "clear");
    wakeAll();
    await waitFor(() => expect(result.current.isAuthenticated).toBe(false));
    expect(clear).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();

    // Puis B se connecte dans l'autre onglet : celui-ci suit, sans rechargement
    tokenStorage.set(jwt("compte-B"), "refresh-B");
    wakeAll();
    await waitFor(() => expect(result.current.user?.id).toBe("compte-B"));
    expect(reload).not.toHaveBeenCalled();
  });

  describe("« Tous les appareils » en réseau lent", () => {
    /** A demande la fermeture de tous ses appareils ; le serveur ne répond pas encore. */
    const pendingLogoutAll = async () => {
      vi.mocked(toast.error).mockClear();
      const { result } = await start(jwt("compte-A"));
      let refuse!: () => void;
      const post = vi.spyOn(apiClient, "post").mockImplementation((url: string) =>
        url === "accounts/logout-all/"
          ? new Promise((_, reject) => (refuse = () => reject({ response: { status: 401 } })))
          : Promise.resolve({ data: url === "accounts/login/" ? { access: jwt("compte-B"), refresh: "refresh-B" } : {} }),
      );
      vi.useFakeTimers();
      act(() => void result.current.logout({ all: true }));
      return { result, post, refuse: () => refuse() };
    };
    const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
    afterEach(() => vi.useRealTimers());

    it.each([
      ["le serveur reste muet", () => undefined],
      ["le jeton de A est refusé", (refuse: () => void) => refuse()],
    ])("B connecté pendant l'attente, puis %s : sa session n'est ni fermée ni utilisée", async (_label, end) => {
      const { result, post, refuse } = await pendingLogoutAll();
      vi.spyOn(axios, "post").mockResolvedValue({ data: { access: jwt("compte-B", 2), refresh: "refresh-B" } });
      await act(async () => result.current.logout());
      await act(async () => void (await result.current.login({ phone: "+243810000002", password: "x" })));

      end(refuse);
      await wait(5000);

      expect(tokenAccount(tokenStorage.getAccess())).toBe("compte-B");
      expect(tokenStorage.getRefresh()).toBe("refresh-B");
      expect(result.current.isAuthenticated).toBe(true);
      expect(toast.error).not.toHaveBeenCalled();
      expect(post.mock.calls.filter(([url]) => url === "accounts/logout-all/")).toEqual([
        ["accounts/logout-all/", { refresh: "refresh-1" }, { headers: { Authorization: `Bearer ${jwt("compte-A")}` } }],
      ]);
    });

    it("session déjà retirée du stockage pendant l'attente : l'onglet est quand même purgé", async () => {
      const { result } = await pendingLogoutAll();
      tokenStorage.clear(); // autre onglet, événement pas encore reçu ici
      await wait(5000);
      expect(result.current.isAuthenticated).toBe(false);
      expect(toast.error).toHaveBeenCalledTimes(1);
    });
  });

  describe("login", () => {
    const loginAs = (account: string) =>
      vi.spyOn(apiClient, "post").mockResolvedValue({ data: { access: jwt(account, 9), refresh: `refresh-${account}` } });

    it("sur la session d'un autre compte : tout ce qui restait de lui est purgé", async () => {
      const { client, result } = await start(jwt("compte-A"));
      client.setQueryData(["account", "favorites"], ["favori de A"]);
      storeInvitationToken(INVITATION);
      guestToken.set("t-1", "code");
      localStorage.setItem(POST_DRAFT_KEY, "{}");
      activeContextStore.set({ userId: "compte-A", type: "ORGANIZATION", id: "11111111-1111-4111-8111-111111111111", name: "Org de A", role: "OWNER", orgType: null });
      loginAs("compte-B");

      await act(async () => void (await result.current.login({ phone: "+243810000002", password: "x" })));

      await waitFor(() => expect(result.current.user?.id).toBe("compte-B"));
      expect(client.getQueryData(["account", "favorites"])).toBeUndefined();
      expect(activeContextStore.get()).toBeNull();
      expect(readInvitationToken()).toBeNull();
      expect(guestToken.get("t-1")).toBeNull();
      expect(localStorage.getItem(POST_DRAFT_KEY)).toBeNull();
      expect(tokenStorage.getRefresh()).toBe("refresh-compte-B");
      wakeAll();
      expect(reload).not.toHaveBeenCalled();
    });

    it("échec de connexion : la session en cours n'est pas touchée", async () => {
      const { client, result } = await start(jwt("compte-A"));
      client.setQueryData(["account", "favorites"], ["favori de A"]);
      vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 401 } });
      await act(async () => {
        await expect(result.current.login({ phone: "+243810000002", password: "x" })).rejects.toBeDefined();
      });
      expect(result.current.user?.id).toBe("compte-A");
      expect(client.getQueryData(["account", "favorites"])).toEqual(["favori de A"]);
    });

    it("visiteur ou même compte : l'invitation en attente est conservée", async () => {
      const visitor = await start(null);
      storeInvitationToken(INVITATION);
      loginAs("compte-A");
      await act(async () => void (await visitor.result.current.login({ phone: "+243810000001", password: "x" })));
      await waitFor(() => expect(visitor.result.current.user?.id).toBe("compte-A"));
      expect(readInvitationToken()).toBe(INVITATION);
      await act(async () => void (await visitor.result.current.login({ phone: "+243810000001", password: "x" })));
      expect(readInvitationToken()).toBe(INVITATION);
    });
  });
});

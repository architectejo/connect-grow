import axios, { AxiosError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AUTH_EXPIRED_EVENT, tokenStorage } from "@/lib/tokens";
import { jwt } from "@/test/jwt";
import apiClient, { resetRefreshState } from "./client";

const reply = (config: InternalAxiosRequestConfig, status: number, data: unknown = {}, headers = {}): Promise<AxiosResponse> => {
  const response = { data, status, statusText: "", headers, config } as AxiosResponse;
  return status >= 200 && status < 300
    ? Promise.resolve(response)
    : Promise.reject(new AxiosError(`HTTP ${status}`, String(status), config, null, response));
};

/** Jeton d'accès périmé, puis rafraîchi, d'un même compte. */
const EXPIRED = jwt("compte-A", 10);
const FRESH = jwt("compte-A", 11);

describe("intercepteur de rafraîchissement du jeton", () => {
  let seen: { url?: string; auth?: string }[];
  let respond: (config: InternalAxiosRequestConfig) => Promise<AxiosResponse>;
  const original = apiClient.defaults.adapter;

  beforeEach(() => {
    localStorage.clear();
    seen = [];
    resetRefreshState();
    apiClient.defaults.adapter = ((config: InternalAxiosRequestConfig) => {
      seen.push({ url: config.url, auth: config.headers.Authorization as string | undefined });
      return respond(config);
    }) as AxiosAdapter;
    tokenStorage.set(EXPIRED, "refresh-1");
  });

  afterEach(() => {
    apiClient.defaults.adapter = original;
    vi.restoreAllMocks();
  });

  it("rafraîchit puis rejoue la requête après un 401", async () => {
    vi.spyOn(axios, "post").mockResolvedValue({ data: { access: FRESH, refresh: "refresh-2" } });
    respond = (config) => (config.headers.Authorization === `Bearer ${FRESH}` ? reply(config, 200, { ok: true }) : reply(config, 401));

    const { data } = await apiClient.get("accounts/me/");

    expect(data).toEqual({ ok: true });
    expect(axios.post).toHaveBeenCalledTimes(1);
    expect(tokenStorage.getRefresh()).toBe("refresh-2");
  });

  it("ne boucle pas et garde la session quand le refresh répond 429", async () => {
    const post = vi.spyOn(axios, "post").mockRejectedValue(
      new AxiosError("429", "429", undefined, null, { status: 429, data: {}, headers: { "retry-after": "20" } } as unknown as AxiosResponse),
    );
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    respond = (config) => reply(config, 401);

    await expect(apiClient.get("accounts/me/")).rejects.toMatchObject({ response: { status: 429 } });

    expect(post).toHaveBeenCalledTimes(1); // un seul essai de refresh
    expect(seen).toHaveLength(1); // la requête d'origine n'est pas rejouée
    expect(tokenStorage.getRefresh()).toBe("refresh-1"); // session conservée
    expect(expired).not.toHaveBeenCalled();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it("ferme la session quand le refresh est refusé (401)", async () => {
    vi.spyOn(axios, "post").mockRejectedValue(
      new AxiosError("401", "401", undefined, null, { status: 401, data: {}, headers: {} } as unknown as AxiosResponse),
    );
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    respond = (config) => (config.headers.Authorization ? reply(config, 401) : reply(config, 200, []));

    await apiClient.get("marketplace/posts/");

    expect(expired).toHaveBeenCalledTimes(1);
    expect(tokenStorage.getAccess()).toBeNull();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it("ne tente aucun rafraîchissement sur la déconnexion", async () => {
    const post = vi.spyOn(axios, "post");
    respond = (config) => reply(config, 401);

    await expect(apiClient.post("accounts/logout/", { refresh: "refresh-1" })).rejects.toMatchObject({ response: { status: 401 } });

    expect(post).not.toHaveBeenCalled();
  });

  it("ne relance pas un 429 ordinaire", async () => {
    const post = vi.spyOn(axios, "post");
    respond = (config) => reply(config, 429, {}, { "retry-after": "5" });

    await expect(apiClient.post("interactions/contacts/", {})).rejects.toMatchObject({ response: { status: 429 } });

    expect(seen).toHaveLength(1);
    expect(post).not.toHaveBeenCalled();
  });

  it("ne retente pas le refresh avant l'échéance du Retry-After après un 429", async () => {
    const post = vi.spyOn(axios, "post").mockRejectedValue(
      new AxiosError("429", "429", undefined, null, { status: 429, data: {}, headers: { "retry-after": "60" } } as unknown as AxiosResponse),
    );
    respond = (config) => reply(config, 401);

    await expect(apiClient.get("accounts/me/")).rejects.toMatchObject({ response: { status: 429 } });
    await expect(apiClient.get("accounts/me/")).rejects.toMatchObject({ response: { status: 429 } });
    expect(post).toHaveBeenCalledTimes(1);

    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.now() + 61_000);
    post.mockResolvedValue({ data: { access: FRESH, refresh: "r2" } });
    respond = (config) => (config.headers.Authorization === `Bearer ${FRESH}` ? reply(config, 200, {}) : reply(config, 401));
    await apiClient.get("accounts/me/");
    vi.useRealTimers();
    expect(post).toHaveBeenCalledTimes(2);
  });

  // --- Compte connecté changé entre le départ d'une requête et son 401 (ECA-04b, audit F1) ---

  const bearer = (user: string, serial: number) => `Bearer ${jwt(user, serial)}`;
  /** Fait attendre la première réponse 401 : `release()` la délivre. Toute autre requête réussit. */
  const heldBack = () => {
    let release!: () => void;
    const gate = new Promise<void>((done) => (release = done));
    respond = async (config) => {
      if (config.headers.Authorization !== bearer("compte-A", 1)) return reply(config, 200, { ok: true });
      await gate;
      return reply(config, 401);
    };
    return () => release();
  };
  const connect = (user: string, serial: number) => tokenStorage.set(jwt(user, serial), `refresh-${user}-${serial}`);
  const tokens = () => [tokenStorage.getAccess(), tokenStorage.getRefresh()];

  it("un autre compte s'est connecté avant le 401 : la requête échoue, sans rejeu ni rafraîchissement à son nom", async () => {
    connect("compte-A", 1);
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { access: jwt("compte-B", 2), refresh: "refresh-compte-B-2" } });
    const release = heldBack();
    const request = apiClient.post("accounts/me/legal/", { accepted_terms_version: "v1" });
    const outcome = expect(request).rejects.toMatchObject({ response: { status: 401 } });
    await vi.waitFor(() => expect(seen).toHaveLength(1));

    tokenStorage.clear();
    connect("compte-B", 1);
    release();

    await outcome;
    expect(seen.map(({ auth }) => auth)).toEqual([bearer("compte-A", 1)]);
    expect(post).not.toHaveBeenCalled();
    expect(tokens()).toEqual([jwt("compte-B", 1), "refresh-compte-B-1"]);
  });

  it.each([
    ["accepté", true],
    ["refusé", false],
  ])("un autre compte s'est connecté pendant le rafraîchissement (%s) : pas de rejeu, sa session est intacte", async (_label, accepted) => {
    connect("compte-A", 1);
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    vi.spyOn(axios, "post").mockImplementation(async () => {
      tokenStorage.clear();
      connect("compte-B", 1);
      if (!accepted) throw new AxiosError("401", "401", undefined, null, { status: 401, data: {}, headers: {} } as unknown as AxiosResponse);
      return { data: { access: jwt("compte-A", 2), refresh: "refresh-compte-A-2" } };
    });
    heldBack()();

    await expect(apiClient.post("accounts/me/legal/", {})).rejects.toMatchObject({ response: { status: 401 } });

    expect(seen).toHaveLength(1);
    expect(tokens()).toEqual([jwt("compte-B", 1), "refresh-compte-B-1"]);
    expect(expired).not.toHaveBeenCalled();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it("déconnexion pendant le rafraîchissement : pas de rejeu, et les jetons ne reviennent pas", async () => {
    connect("compte-A", 1);
    vi.spyOn(axios, "post").mockImplementation(async () => {
      tokenStorage.clear();
      return { data: { access: jwt("compte-A", 2), refresh: "refresh-compte-A-2" } };
    });
    heldBack()();

    await expect(apiClient.post("accounts/me/legal/", {})).rejects.toMatchObject({ response: { status: 401 } });

    expect(seen).toHaveLength(1);
    expect(tokens()).toEqual([null, null]);
  });

  it("même compte, plusieurs requêtes en attente : un seul rafraîchissement, toutes rejouées", async () => {
    connect("compte-A", 1);
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { access: jwt("compte-A", 2), refresh: "refresh-compte-A-2" } });
    const release = heldBack();
    const requests = Promise.all([apiClient.get("accounts/me/"), apiClient.get("accounts/contexts/"), apiClient.post("accounts/me/legal/", {})]);
    await vi.waitFor(() => expect(seen).toHaveLength(3));
    release();

    expect((await requests).map(({ data }) => data)).toEqual([{ ok: true }, { ok: true }, { ok: true }]);
    expect(post).toHaveBeenCalledTimes(1);
    expect(seen.slice(3).map(({ auth }) => auth)).toEqual([bearer("compte-A", 2), bearer("compte-A", 2), bearer("compte-A", 2)]);
    expect(tokens()).toEqual([jwt("compte-A", 2), "refresh-compte-A-2"]);
  });

  // --- Onglets et jetons (SEC-SESSION) ---

  const refused = () => new AxiosError("401", "401", undefined, null, { status: 401, data: {}, headers: {} } as unknown as AxiosResponse);

  it("deux onglets du même compte : rafraîchissement refusé car l'autre onglet l'a déjà fait, la session continue", async () => {
    tokenStorage.set(jwt("compte-A", 1), jwt("compte-A", 101));
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    vi.spyOn(axios, "post").mockImplementation(async () => {
      tokenStorage.set(jwt("compte-A", 2), jwt("compte-A", 102)); // rangés par l'autre onglet
      throw refused(); // le jeton de rafraîchissement envoyé ici est déjà utilisé
    });
    heldBack()();

    const { data } = await apiClient.post("accounts/me/legal/", {});

    expect(data).toEqual({ ok: true });
    expect(seen.map(({ auth }) => auth)).toEqual([bearer("compte-A", 1), bearer("compte-A", 2)]);
    expect(tokens()).toEqual([jwt("compte-A", 2), jwt("compte-A", 102)]);
    expect(expired).not.toHaveBeenCalled();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it("jetons illisibles et différents : traités comme deux comptes, aucun rejeu", async () => {
    tokenStorage.set("illisible-1", "refresh-1");
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { access: "illisible-3", refresh: "refresh-3" } });
    let release!: () => void;
    const gate = new Promise<void>((done) => (release = done));
    respond = async (config) => {
      if (config.headers.Authorization !== "Bearer illisible-1") return reply(config, 200, {});
      await gate;
      return reply(config, 401);
    };
    const outcome = expect(apiClient.post("accounts/me/legal/", {})).rejects.toMatchObject({ response: { status: 401 } });
    await vi.waitFor(() => expect(seen).toHaveLength(1));
    tokenStorage.set("illisible-2", "refresh-2");
    release();

    await outcome;
    expect(seen).toHaveLength(1);
    expect(post).not.toHaveBeenCalled();
  });

  it("jeton illisible resté le même : il est rafraîchi, pour ne pas bloquer la session", async () => {
    tokenStorage.set("illisible-1", "refresh-1");
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { access: FRESH, refresh: "refresh-2" } });
    respond = (config) => (config.headers.Authorization === `Bearer ${FRESH}` ? reply(config, 200, { ok: true }) : reply(config, 401));

    // Le compte du jeton envoyé est inconnu : cette requête échoue, la suivante part avec le nouveau jeton
    await expect(apiClient.get("accounts/me/")).rejects.toMatchObject({ response: { status: 401 } });
    expect(post).toHaveBeenCalledTimes(1);
    expect((await apiClient.get("accounts/me/")).data).toEqual({ ok: true });
  });

  it("rafraîchissement d'un autre compte encore en cours : jamais utilisé pour rejouer la requête du nouveau compte", async () => {
    connect("compte-A", 1);
    let finish!: () => void;
    vi.spyOn(axios, "post").mockReturnValue(new Promise((done) => (finish = () => done({ data: { access: jwt("compte-A", 2), refresh: "r" } }))) as never);
    respond = (config) => (seen.length <= 2 ? reply(config, 401) : reply(config, 200, { ok: true }));
    const ofA = expect(apiClient.post("accounts/me/legal/", { de: "A" })).rejects.toMatchObject({ response: { status: 401 } });
    await vi.waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1));
    tokenStorage.clear();
    connect("compte-B", 1);
    const ofB = expect(apiClient.post("accounts/me/legal/", { de: "B" })).rejects.toMatchObject({ response: { status: 401 } });
    await vi.waitFor(() => expect(seen).toHaveLength(2));
    finish();

    await ofA;
    await ofB;
    expect(seen.map(({ auth }) => auth)).toEqual([bearer("compte-A", 1), bearer("compte-B", 1)]);
    expect(tokens()).toEqual([jwt("compte-B", 1), "refresh-compte-B-1"]);
  });

  it("rafraîchissement d'un autre compte refusé après coup : la session du nouveau compte n'est pas fermée", async () => {
    connect("compte-A", 1);
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    let refuse!: () => void;
    vi.spyOn(axios, "post").mockReturnValue(new Promise((_, fail) => (refuse = () => fail(refused()))) as never);
    respond = (config) => reply(config, 401);
    const ofA = expect(apiClient.get("accounts/me/")).rejects.toMatchObject({ response: { status: 401 } });
    await vi.waitFor(() => expect(axios.post).toHaveBeenCalledTimes(1));
    connect("compte-B", 1);
    const ofB = expect(apiClient.get("accounts/me/")).rejects.toMatchObject({ response: { status: 401 } });
    await vi.waitFor(() => expect(seen).toHaveLength(2));
    refuse();

    await ofA;
    await ofB;
    expect(tokens()).toEqual([jwt("compte-B", 1), "refresh-compte-B-1"]);
    expect(expired).not.toHaveBeenCalled();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it("en-tête Authorization fixé par l'appelant : respecté (déconnexion d'un compte déjà remplacé)", async () => {
    connect("compte-B", 1);
    respond = (config) => reply(config, 200, {});
    await apiClient.delete("interactions/push/devices/", { headers: { Authorization: bearer("compte-A", 1) } });
    await apiClient.get("accounts/me/");
    expect(seen.map(({ auth }) => auth)).toEqual([bearer("compte-A", 1), bearer("compte-B", 1)]);
  });
});

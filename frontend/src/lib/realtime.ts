import { useSyncExternalStore } from "react";
import { API_URL } from "@/config/env";

/**
 * Temps réel (CDC §3.15, §5.5). Les WebSocket vont du serveur vers le client et ne portent que des identifiants : à
 * chaque événement, les données sont relues par l'API HTTP. Le jeton part dans la première trame, jamais dans l'URL.
 * Si la connexion échoue, les pages continuent par actualisation HTTP périodique.
 */
export type RealtimeChannel = "messaging" | "notifications";
export type RealtimeStatus = "idle" | "connected" | "disconnected";

export interface RealtimeEvent {
  type: string;
  conversation?: string;
  message?: string;
  notification?: string;
}

export const CLOSE_UNAUTHORIZED = 4401;
export const PING_MS = 25_000;
export const MAX_RETRY_MS = 30_000;

export const realtimeUrl = (channel: RealtimeChannel, apiUrl: string = API_URL): string => {
  const url = new URL(apiUrl, globalThis.location?.origin);
  return `${url.protocol === "https:" ? "wss:" : "ws:"}//${url.host}/ws/${channel}/`;
};

/** Délai avant la tentative n (1, 2, 4… secondes, plafonné à 30 s). */
export const retryDelay = (attempt: number): number => Math.min(MAX_RETRY_MS, 1000 * 2 ** Math.max(0, attempt - 1));

const statuses: Record<RealtimeChannel, RealtimeStatus> = { messaging: "idle", notifications: "idle" };
const listeners = new Set<() => void>();

export function setRealtimeStatus(channel: RealtimeChannel, status: RealtimeStatus): void {
  if (statuses[channel] === status) return;
  statuses[channel] = status;
  listeners.forEach((listener) => listener());
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

export const useRealtimeStatus = (channel: RealtimeChannel): RealtimeStatus =>
  useSyncExternalStore(subscribe, () => statuses[channel], () => "idle");

interface ConnectOptions {
  getToken: () => string | null;
  /** Appelé après un refus 4401 (jeton expiré) pour obtenir un jeton neuf avant de se reconnecter. */
  refreshToken: () => Promise<unknown>;
  /** Connexion authentifiée (première fois ou reconnexion) : recharger l'historique manqué. */
  onReady: () => void;
  onEvent: (event: RealtimeEvent) => void;
}

/** Ouvre le canal et le maintient (reconnexion progressive). Renvoie la fonction de fermeture. */
export function connectRealtime(channel: RealtimeChannel, { getToken, refreshToken, onReady, onEvent }: ConnectOptions): () => void {
  let socket: WebSocket | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;
  let pingTimer: ReturnType<typeof setInterval> | undefined;
  let attempt = 0;
  let stopped = false;

  const schedule = (delay: number) => {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(open, delay);
  };

  function open() {
    clearTimeout(retryTimer);
    if (stopped || typeof WebSocket === "undefined") return;
    let current: WebSocket;
    try {
      current = new WebSocket(realtimeUrl(channel));
    } catch {
      setRealtimeStatus(channel, "disconnected");
      schedule(retryDelay(++attempt));
      return;
    }
    socket = current;
    current.onopen = () => current.send(JSON.stringify({ type: "auth", token: getToken() ?? "" }));
    current.onmessage = ({ data }) => {
      let event: RealtimeEvent;
      try {
        event = JSON.parse(String(data));
      } catch {
        return;
      }
      if (event.type === "ready") {
        attempt = 0;
        setRealtimeStatus(channel, "connected");
        clearInterval(pingTimer);
        pingTimer = setInterval(() => current.readyState === 1 && current.send(JSON.stringify({ type: "ping" })), PING_MS);
        onReady();
      } else if (event.type !== "pong" && event.type !== "error") {
        onEvent(event);
      }
    };
    current.onclose = ({ code }) => {
      if (stopped || socket !== current) return;
      clearInterval(pingTimer);
      socket = null;
      setRealtimeStatus(channel, "disconnected");
      const delay = retryDelay(++attempt);
      if (code === CLOSE_UNAUTHORIZED) void refreshToken().finally(() => !stopped && schedule(delay));
      else schedule(delay);
    };
  }

  // Retour du réseau : on n'attend pas la fin du délai en cours
  const onOnline = () => {
    if (!socket) open();
  };
  window.addEventListener("online", onOnline);
  open();

  return () => {
    stopped = true;
    clearTimeout(retryTimer);
    clearInterval(pingTimer);
    window.removeEventListener("online", onOnline);
    socket?.close();
    socket = null;
    setRealtimeStatus(channel, "idle");
  };
}

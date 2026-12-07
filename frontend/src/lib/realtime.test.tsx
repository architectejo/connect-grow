import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RealtimeBridge } from "@/components/realtime/RealtimeBridge";
import { messageKeys, messagesRefetchInterval, REALTIME_SAFETY_POLL_MS } from "@/hooks/use-messages";
import { connectRealtime, realtimeUrl, retryDelay, useRealtimeStatus } from "./realtime";

const auth = vi.hoisted(() => ({ value: { isAuthenticated: true, user: { id: "u1" } } as unknown }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth.value, ME_QUERY_KEY: ["accounts", "me"] }));

class FakeSocket {
  static all: FakeSocket[] = [];
  readyState = 1;
  sent: string[] = [];
  closed = false;
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: (event: { code: number }) => void;
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.closed = true;
  }
  receive(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) });
  }
}

const options = () => ({ getToken: () => "jeton", refreshToken: vi.fn(async () => "neuf"), onReady: vi.fn(), onEvent: vi.fn() });

beforeEach(() => {
  FakeSocket.all = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("canal temps réel", () => {
  it("construit l'URL sans aucun jeton et envoie le jeton dans la première trame", () => {
    expect(realtimeUrl("messaging", "http://localhost:8000/api/v1/")).toBe("ws://localhost:8000/ws/messaging/");
    expect(realtimeUrl("notifications", "https://connecte.example/api/v1/")).toBe("wss://connecte.example/ws/notifications/");
    const close = connectRealtime("messaging", options());
    const [socket] = FakeSocket.all;
    expect(socket.url).not.toContain("jeton");
    socket.onopen?.();
    expect(JSON.parse(socket.sent[0])).toEqual({ type: "auth", token: "jeton" });
    close();
    expect(socket.closed).toBe(true);
  });

  it("se reconnecte après une coupure et signale l'état (repli HTTP)", () => {
    const opts = options();
    const status = renderHook(() => useRealtimeStatus("messaging"));
    let close = () => {};
    act(() => void (close = connectRealtime("messaging", opts)));
    act(() => FakeSocket.all[0].receive({ type: "ready" }));
    expect(status.result.current).toBe("connected");
    expect(opts.onReady).toHaveBeenCalledTimes(1);
    act(() => FakeSocket.all[0].onclose?.({ code: 1006 }));
    expect(status.result.current).toBe("disconnected");
    act(() => void vi.advanceTimersByTime(retryDelay(1)));
    expect(FakeSocket.all).toHaveLength(2);
    act(() => FakeSocket.all[1].receive({ type: "ready" }));
    expect(opts.onReady).toHaveBeenCalledTimes(2);
    act(() => close());
    expect(status.result.current).toBe("idle");
  });

  it("jeton refusé (4401) : rafraîchit la session avant de se reconnecter ; plus rien après fermeture", async () => {
    const opts = options();
    const close = connectRealtime("notifications", opts);
    FakeSocket.all[0].onclose?.({ code: 4401 });
    await vi.advanceTimersByTimeAsync(retryDelay(1));
    expect(opts.refreshToken).toHaveBeenCalledTimes(1);
    expect(FakeSocket.all).toHaveLength(2);
    close();
    FakeSocket.all[1].onclose?.({ code: 1000 });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeSocket.all).toHaveLength(2);
  });

  it("espace les tentatives et plafonne à 30 s ; actualisation HTTP ralentie quand le direct fonctionne", () => {
    expect([1, 2, 3, 10].map(retryDelay)).toEqual([1000, 2000, 4000, 30_000]);
    expect(messagesRefetchInterval(null, true)).toBe(REALTIME_SAFETY_POLL_MS);
  });
});

describe("RealtimeBridge", () => {
  const renderBridge = () => {
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const view = render(<RealtimeBridge />, { wrapper });
    return { invalidate, ...view };
  };

  it("un message reçu recharge la liste et la conversation concernée ; la déconnexion ferme les canaux", () => {
    const { invalidate, unmount } = renderBridge();
    expect(FakeSocket.all.map((s) => new URL(s.url).pathname)).toEqual(["/ws/messaging/", "/ws/notifications/"]);
    FakeSocket.all[0].receive({ type: "message.created", conversation: "c1", message: "m1" });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: messageKeys.conversations });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: messageKeys.thread("c1") });
    FakeSocket.all[1].receive({ type: "notification.created", notification: "n1" });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["account", "notifications"] });
    unmount();
    expect(FakeSocket.all.every((s) => s.closed)).toBe(true);
  });

  it("visiteur : aucune connexion", () => {
    auth.value = { isAuthenticated: false, user: null };
    renderBridge();
    expect(FakeSocket.all).toHaveLength(0);
  });
});

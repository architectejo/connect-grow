import { afterEach, describe, expect, it, vi } from "vitest";
import { releasePushSubscription, urlBase64ToUint8Array } from "./push";

describe("urlBase64ToUint8Array", () => {
  it("décode une clé base64url avec ou sans bourrage", () => {
    expect(Array.from(urlBase64ToUint8Array("AQID"))).toEqual([1, 2, 3]);
    expect(Array.from(urlBase64ToUint8Array("-_8"))).toEqual([251, 255]);
  });
});

describe("releasePushSubscription", () => {
  const original = Object.getOwnPropertyDescriptor(navigator, "serviceWorker");
  afterEach(() => {
    if (original) Object.defineProperty(navigator, "serviceWorker", original);
    else Reflect.deleteProperty(navigator, "serviceWorker");
    Reflect.deleteProperty(window, "PushManager");
    Reflect.deleteProperty(window, "Notification");
    vi.useRealTimers();
  });

  function install(subscription: unknown) {
    Object.defineProperty(window, "PushManager", { value: class {}, configurable: true });
    Object.defineProperty(window, "Notification", { value: class {}, configurable: true });
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: { getRegistration: vi.fn().mockResolvedValue({ pushManager: { getSubscription: vi.fn().mockResolvedValue(subscription) } }) },
    });
  }

  it("révoque côté serveur avec l'endpoint et désabonne le navigateur", async () => {
    const unsubscribe = vi.fn().mockResolvedValue(true);
    install({ endpoint: "https://push.example/abc", unsubscribe });
    const revoke = vi.fn().mockResolvedValue(undefined);
    await releasePushSubscription(revoke);
    expect(revoke).toHaveBeenCalledWith("https://push.example/abc");
    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });

  it("ignore l'erreur serveur et désabonne quand même", async () => {
    const unsubscribe = vi.fn().mockResolvedValue(true);
    install({ endpoint: "e", unsubscribe });
    await expect(releasePushSubscription(vi.fn().mockRejectedValue(new Error("réseau")))).resolves.toBeUndefined();
    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });

  it("sans révocation fournie : désabonnement local seul", async () => {
    const unsubscribe = vi.fn().mockResolvedValue(true);
    install({ endpoint: "e", unsubscribe });
    await releasePushSubscription();
    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });

  it("sans abonnement : ne fait rien et ne rejette pas", async () => {
    install(null);
    const revoke = vi.fn();
    await expect(releasePushSubscription(revoke)).resolves.toBeUndefined();
    expect(revoke).not.toHaveBeenCalled();
  });

  it("navigateur sans push : ne fait rien", async () => {
    const revoke = vi.fn();
    await expect(releasePushSubscription(revoke)).resolves.toBeUndefined();
    expect(revoke).not.toHaveBeenCalled();
  });

  it("le serveur ne répond jamais : le navigateur est désabonné aussitôt, sans attendre de délai", async () => {
    const unsubscribe = vi.fn().mockResolvedValue(true);
    install({ endpoint: "https://push.example/abc", unsubscribe });
    const revoke = vi.fn(() => new Promise(() => {}));
    vi.useFakeTimers(); // aucun délai ne s'écoule
    await releasePushSubscription(revoke);
    expect(revoke).toHaveBeenCalledWith("https://push.example/abc");
    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });

  it("rend la main au bout de 2 s même si le navigateur ne répond pas", async () => {
    vi.useFakeTimers();
    install({ endpoint: "e", unsubscribe: () => new Promise(() => {}) });
    const done = vi.fn();
    void releasePushSubscription(vi.fn().mockResolvedValue(undefined)).then(done);
    await vi.advanceTimersByTimeAsync(1900);
    expect(done).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(200);
    expect(done).toHaveBeenCalled();
  });
});

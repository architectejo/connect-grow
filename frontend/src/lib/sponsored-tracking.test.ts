import { afterEach, describe, expect, it, vi } from "vitest";
import { sendSponsoredEvent } from "./sponsored-tracking";

afterEach(() => vi.unstubAllGlobals());

describe("sendSponsoredEvent", () => {
  it("envoie un POST JSON keepalive, sans cookie ni jeton d'authentification, et ignore les doublons", () => {
    const fetchMock = vi.fn().mockResolvedValue({ status: 204 });
    vi.stubGlobal("fetch", fetchMock);
    sendSponsoredEvent("impression", ["a", "a", "b"]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/promotions\/sponsored\/events\/$/);
    expect(init.method).toBe("POST");
    expect(init.keepalive).toBe(true);
    expect(init.credentials).toBe("omit");
    expect(init.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(init.body)).toEqual({ type: "impression", tokens: ["a", "b"] });
  });

  it("n'envoie rien sans jeton, plafonne à 20 jeton et ignore tout échec", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("réseau"));
    vi.stubGlobal("fetch", fetchMock);
    sendSponsoredEvent("click", []);
    expect(fetchMock).not.toHaveBeenCalled();
    sendSponsoredEvent("click", Array.from({ length: 30 }, (_, i) => `t${i}`));
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).tokens).toHaveLength(20);
    await Promise.resolve();
  });

  it("ne lève jamais, même si fetch lève de façon synchrone", () => {
    vi.stubGlobal("fetch", () => {
      throw new Error("boom");
    });
    expect(() => sendSponsoredEvent("click", ["a"])).not.toThrow();
  });
});

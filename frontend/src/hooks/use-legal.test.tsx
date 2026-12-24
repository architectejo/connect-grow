import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { MyLegalStatus } from "@/api/types";
import { tokenStorage } from "@/lib/tokens";
import { jwt } from "@/test/jwt";
import { hidesLegalNotice, isOutdatedLegalVersion, legalKeys, legalVersionPath, useAcceptLegal } from "./use-legal";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const versions = { cgu: "2026-12-v1", confidentialite: "2026-12-v1" };
const upToDate: MyLegalStatus = { acceptances: [], current: versions, up_to_date: true };
const outdated: MyLegalStatus = { ...upToDate, up_to_date: false };
/** État du compte connecté ensuite sur le même appareil. */
const stateB: MyLegalStatus = { acceptances: [{ document: "cgu", version: "2026-11-v0", accepted_at: "2026-11-01T10:00:00Z" }], current: versions, up_to_date: false };

const setup = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { client, ...renderHook(() => useAcceptLegal(), { wrapper }) };
};

afterEach(() => {
  localStorage.clear();
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

describe("legalVersionPath", () => {
  it("version précise (encodée) ou version en vigueur", () => {
    expect(legalVersionPath("cgu", "2026-12-v1")).toBe("/cgu?version=2026-12-v1");
    expect(legalVersionPath("confidentialite", "v 1&x")).toBe("/confidentialite?version=v%201%26x");
    expect(legalVersionPath("confidentialite")).toBe("/confidentialite");
    // Jamais de paramètre vide : le serveur répondrait 404
    expect(legalVersionPath("cgu", "")).toBe("/cgu");
  });
});

describe("hidesLegalNotice", () => {
  it("masque sur les documents et sur l'onglet Sécurité des paramètres seulement", () => {
    expect(hidesLegalNotice("/cgu", "?version=2026-12-v1")).toBe(true);
    expect(hidesLegalNotice("/confidentialite/", "")).toBe(true);
    expect(hidesLegalNotice("/settings", "?tab=security")).toBe(true);
    expect(hidesLegalNotice("/settings", "")).toBe(false);
    expect(hidesLegalNotice("/settings", "?tab=contact")).toBe(false);
    expect(hidesLegalNotice("/", "")).toBe(false);
    expect(hidesLegalNotice("/marketplace", "?tab=security")).toBe(false);
  });
});

describe("isOutdatedLegalVersion", () => {
  it("seulement un 400 portant sur un des champs de version", () => {
    const error = (status: number, data: unknown) => ({ response: { status, data } });
    expect(isOutdatedLegalVersion(error(400, { accepted_terms_version: ["Version périmée."] }))).toBe(true);
    expect(isOutdatedLegalVersion(error(400, { accepted_privacy_version: ["Version périmée."] }))).toBe(true);
    expect(isOutdatedLegalVersion(error(400, { detail: "Corps illisible." }))).toBe(false);
    expect(isOutdatedLegalVersion(error(429, { accepted_terms_version: ["x"] }))).toBe(false);
    expect(isOutdatedLegalVersion(new Error("réseau"))).toBe(false);
  });
});

describe("useAcceptLegal", () => {
  it("hors ligne : l'appel part et échoue tout de suite, jamais mis en attente du réseau", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, message: "Network Error" });
    const { client, result } = setup();
    client.setQueryData(legalKeys.mine, outdated);
    act(() => onlineManager.setOnline(false));
    await act(async () => {
      await expect(result.current.accept(versions)).rejects.toMatchObject({ message: "Network Error" });
    });
    expect(post).toHaveBeenCalledOnce();
  });

  it("cache vidé pendant l'envoi (déconnexion) : la réponse n'est pas réécrite", async () => {
    const { client, result } = setup();
    client.setQueryData(legalKeys.mine, outdated);
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      client.clear();
      return { data: upToDate };
    });
    await act(async () => {
      await result.current.accept(versions);
    });
    expect(client.getQueryData(legalKeys.mine)).toBeUndefined();
  });

  it("un autre compte s'est connecté pendant l'envoi : son état n'est pas écrasé et accept renvoie false", async () => {
    const { client, result } = setup();
    client.setQueryData(legalKeys.mine, outdated);
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      client.clear();
      client.setQueryData(legalKeys.mine, stateB);
      return { data: upToDate };
    });
    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.accept(versions);
    });
    expect(client.getQueryData(legalKeys.mine)).toEqual(stateB);
    expect(accepted).toBe(false);
  });

  it.each([
    ["réponse", async () => ({ data: upToDate })],
    ["refus de version", () => Promise.reject({ isAxiosError: true, response: { status: 400, data: { accepted_terms_version: ["Version périmée."] } } })],
  ])("connexion d'un autre compte par-dessus la session (cache conservé), puis %s : rien n'est écrit ni relu", async (_label, answer) => {
    tokenStorage.set(jwt("compte-A"), "refresh-A");
    const { client, result } = setup();
    client.setQueryData(legalKeys.mine, outdated);
    const invalidate = vi.spyOn(client, "invalidateQueries");
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      tokenStorage.set(jwt("compte-B"), "refresh-B");
      client.setQueryData(legalKeys.mine, stateB);
      return answer();
    });
    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.accept(versions);
    });
    expect(client.getQueryData(legalKeys.mine)).toEqual(stateB);
    expect(accepted).toBe(false);
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("jeton du même compte renouvelé pendant l'envoi : l'accord est bien pris en compte", async () => {
    tokenStorage.set(jwt("compte-A", 1), "refresh-1");
    const { client, result } = setup();
    client.setQueryData(legalKeys.mine, outdated);
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      tokenStorage.set(jwt("compte-A", 2), "refresh-2");
      return { data: upToDate };
    });
    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.accept(versions);
    });
    expect(accepted).toBe(true);
    expect(client.getQueryData(legalKeys.mine)).toEqual(upToDate);
  });

  it("échec reçu après un changement de compte : accept renvoie false, sans erreur à afficher ni relecture", async () => {
    const { client, result } = setup();
    client.setQueryData(legalKeys.mine, outdated);
    const invalidate = vi.spyOn(client, "invalidateQueries");
    vi.spyOn(apiClient, "post").mockImplementation(async () => {
      client.clear();
      client.setQueryData(legalKeys.mine, stateB);
      throw { isAxiosError: true, response: { status: 400, data: { accepted_terms_version: ["Version périmée."] } } };
    });
    let accepted: boolean | undefined;
    await act(async () => {
      accepted = await result.current.accept(versions);
    });
    expect(accepted).toBe(false);
    expect(invalidate).not.toHaveBeenCalled();
    expect(client.getQueryData(legalKeys.mine)).toEqual(stateB);
  });
});

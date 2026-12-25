import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { AxiosError } from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import apiClient from "@/api/client";
import { isNetworkError } from "@/lib/api-errors";
import { useCreateCampaign } from "./use-campaigns";
import { useSetContactPhone, useVerifyContactPhone } from "./use-contact-settings";
import { useCreateEvent } from "./use-events";
import { useCreatePlan } from "./use-subscriptions";

afterEach(() => {
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

/** Écritures dont le profil vient de l'en-tête X-Context, posé au moment de l'envoi (lib/context-header.ts). */
const writes: [string, () => { mutateAsync: (input: never) => Promise<unknown> }, unknown][] = [
  ["création d'une campagne", useCreateCampaign, { title: "x" }],
  ["création d'un événement", useCreateEvent, { title: "x" }],
  ["création d'une formule", useCreatePlan, { name: "x" }],
  ["numéro de contact", useSetContactPhone, { use_login_phone: true }],
  ["code du numéro de contact", useVerifyContactPhone, "123456"],
];

describe("écritures du profil actif, hors ligne (SEC-SESSION)", () => {
  it.each(writes)("%s : échoue aussitôt, jamais gardée pour partir plus tard au nom d'un autre profil", async (_label, useWrite, input) => {
    const failure = () => Promise.reject(new AxiosError("Network Error", "ERR_NETWORK"));
    const requests = [vi.spyOn(apiClient, "post").mockImplementation(failure), vi.spyOn(apiClient, "put").mockImplementation(failure)];
    const sent = () => requests.reduce((total, { mock }) => total + mock.calls.length, 0);
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useWrite(), { wrapper });
    act(() => onlineManager.setOnline(false));

    const outcome = vi.fn();
    await act(async () => {
      void result.current.mutateAsync(input as never).catch(outcome);
      await new Promise((done) => setTimeout(done, 20));
    });
    expect(client.getMutationCache().getAll()[0].state.isPaused).toBe(false);
    expect(isNetworkError(outcome.mock.calls[0]?.[0])).toBe(true);

    await act(async () => onlineManager.setOnline(true));
    expect(sent()).toBe(1);
  });
});

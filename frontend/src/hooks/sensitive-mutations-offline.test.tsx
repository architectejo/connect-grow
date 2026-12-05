import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { useAcceptInvitation, useChangeMemberRole, useRemoveMember, useConfirmInvitation, useCreateInvitation, useDeclineInvitation, useRejectInvitation, useRevokeInvitation } from "./use-organization-team";
import { clearInvitationToken, storeInvitationToken } from "@/lib/invitation-token";
import { useAcceptNomination, useCancelNomination, useCreateNomination, useDeclineNomination } from "./use-primary-admin-nominations";
import { useRegenerateConfirmationCode, useWithdrawAwaitingInvitation } from "./use-my-awaiting-invitations";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { id: "compte-A" } }) }));

const ORG = "11111111-1111-4111-8111-111111111111";
const ID = "44444444-4444-4444-8444-444444444444";
const NETWORK = { isAxiosError: true, message: "Network Error" };

afterEach(() => {
  clearInvitationToken();
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

/**
 * Une mutation sensible lancée hors ligne part tout de suite (et échoue) : elle n'est jamais mise en pause
 * puis exécutée au retour du réseau, à l'insu de l'utilisateur.
 */
describe("mutations sensibles : jamais en pause hors ligne", () => {
  const cases: Array<[string, () => { mutate: (v: never) => void; isPaused: boolean }, unknown]> = [
    ["proposer", () => useCreateNomination(ORG) as never, {}],
    ["accepter une nomination", () => useAcceptNomination(ORG) as never, ID],
    ["refuser une nomination", () => useDeclineNomination(ORG) as never, ID],
    ["annuler une nomination", () => useCancelNomination(ORG) as never, ID],
    ["créer une invitation", () => useCreateInvitation(ORG) as never, {}],
    ["révoquer une invitation", () => useRevokeInvitation(ORG) as never, ID],
    ["accepter une invitation", () => useAcceptInvitation() as never, undefined],
    ["refuser une invitation", () => useDeclineInvitation() as never, undefined],
    ["confirmer", () => useConfirmInvitation(ORG) as never, { invitationId: ID, body: { confirm: true, password: "x", code: "123456" } }],
    ["rejeter", () => useRejectInvitation(ORG) as never, ID],
    ["régénérer le code", () => useRegenerateConfirmationCode() as never, ID],
    ["changer le rôle d'un membre", () => useChangeMemberRole(ORG) as never, { membershipId: ID, body: { role: "MEMBER" } }],
    ["retirer un membre", () => useRemoveMember(ORG) as never, ID],
    ["retirer sa demande", () => useWithdrawAwaitingInvitation() as never, ID],
  ];

  it.each(cases)("%s : l'appel part hors ligne, sans pause", async (_name, useHook, variables) => {
    storeInvitationToken("jeton-test");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const del = vi.spyOn(apiClient, "delete").mockRejectedValue(NETWORK);
    const patch = vi.spyOn(apiClient, "patch").mockRejectedValue(NETWORK);
    const calls = () => post.mock.calls.length + del.mock.calls.length + patch.mock.calls.length;
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(useHook, { wrapper });
    act(() => onlineManager.setOnline(false));
    await act(async () => {
      result.current.mutate(variables as never);
      await Promise.resolve();
    });
    expect(result.current.isPaused).toBe(false);
    expect(calls()).toBe(1);
    // Retour du réseau : aucune exécution supplémentaire
    act(() => onlineManager.setOnline(true));
    await act(async () => {
      await Promise.resolve();
    });
    expect(calls()).toBe(1);
  });
});

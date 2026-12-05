import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { PrimaryAdminNomination } from "@/api/types";
import { contextsKeys } from "./use-contexts";
import { teamKeys } from "./use-organization-team";
import { organizationKeys } from "./use-organizations";
import { useAcceptNomination, useCancelNomination, useCreateNomination, useDeclineNomination, useNominations } from "./use-primary-admin-nominations";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const ORG = "11111111-1111-4111-8111-111111111111";
const N1 = "44444444-4444-4444-8444-444444444444";
const N2 = "55555555-5555-4555-8555-555555555555";
const M1 = "22222222-2222-4222-8222-222222222222";
const PASSWORD = "s3cret-Pass";

const nomination = (id: string, extra: Partial<PrimaryAdminNomination> = {}): PrimaryAdminNomination => ({
  nomination_id: id,
  kind: "PROMOTE",
  status: "PENDING_ACCEPTANCE",
  target: { membership_id: M1, display_name: "Marie K." },
  initiated_by_display_name: "Paul M.",
  initiator_new_role: null,
  requires_review: false,
  created_at: "2026-11-27T08:00:00Z",
  expires_at: "2026-12-04T08:00:00Z",
  decided_at: null,
  is_target_me: false,
  is_mine: true,
  can_cancel: true,
  ...extra,
});
const page = (results: PrimaryAdminNomination[], next: string | null = null) => ({ data: { count: results.length, next, previous: null, results } });
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const wrapperFor = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
const coded = (status: number, code: string) => ({ response: { status, data: { detail: "x", code } } });
const NETWORK = { isAxiosError: true, message: "Network Error" };

afterEach(() => {
  vi.restoreAllMocks();
  onlineManager.setOnline(true);
});

describe("useNominations", () => {
  it("GET ?status=open (tous les rôles), puis ?page=2 ; dédoublonne et ne garde que les nominations ouvertes", async () => {
    const get = vi
      .spyOn(apiClient, "get")
      .mockResolvedValueOnce(page([nomination(N1), nomination(N2, { status: "EXPIRED" })], "http://x/?page=2"))
      .mockResolvedValueOnce(page([nomination(N1), nomination(N2, { status: "PENDING_REVIEW" })]));
    const { result } = renderHook(() => useNominations(ORG), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/`, { params: { status: "open" } });
    expect(result.current.data?.nominations.map((n) => n.nomination_id)).toEqual([N1]);
    await act(async () => {
      await result.current.fetchNextPage();
    });
    expect(get).toHaveBeenLastCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/`, { params: { status: "open", page: 2 } });
    await waitFor(() => expect(result.current.data?.nominations.map((n) => n.nomination_id)).toEqual([N1, N2]));
  });

  it("clé sans identifiant de personne ni secret ; aucune lecture sans organisation", () => {
    expect(teamKeys.nominations(ORG)).toEqual(["organizations", "nominations", ORG]);
    const get = vi.spyOn(apiClient, "get");
    renderHook(() => useNominations(undefined), { wrapper: wrapperFor(newClient()) });
    expect(get).not.toHaveBeenCalled();
  });
});

describe("mutations de nomination", () => {
  let client: QueryClient;
  let invalidate: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    client = newClient();
    invalidate = vi.spyOn(client, "invalidateQueries");
  });
  const invalidated = () => invalidate.mock.calls.map((call) => JSON.stringify((call[0] as { queryKey: unknown }).queryKey));

  it("créer : POST avec le corps tel quel, mot de passe seulement dans le corps, nominations rechargées, mutation purgée au démontage", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 201, data: nomination(N1) });
    const { result, unmount } = renderHook(() => useCreateNomination(ORG), { wrapper: wrapperFor(client) });
    const body = { membership_id: M1, kind: "TRANSFER" as const, my_new_role: "EDITOR" as const, confirm: true as const, password: PASSWORD };
    await act(async () => {
      await result.current.mutateAsync(body);
    });
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/`, body);
    expect(post.mock.calls[0][0]).not.toContain(PASSWORD);
    expect(post.mock.calls.some(([url]) => String(url).includes("transfer-ownership"))).toBe(false);
    expect(invalidated()).toEqual([JSON.stringify(teamKeys.nominations(ORG))]);
    expect(JSON.stringify(client.getQueryCache().getAll().map((q) => q.queryKey))).not.toContain(PASSWORD);
    expect(client.getMutationCache().getAll().every((m) => m.gcTime === 0)).toBe(true);
    unmount();
    await waitFor(() => expect(client.getMutationCache().getAll()).toHaveLength(0));
  });

  it("créer : aucune relance automatique ; 409 nomination_already_open recharge les nominations ; 400 password_required ne recharge rien", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValueOnce(coded(409, "nomination_already_open")).mockRejectedValueOnce(coded(400, "password_required"));
    const { result } = renderHook(() => useCreateNomination(ORG), { wrapper: wrapperFor(client) });
    const body = { membership_id: M1, kind: "PROMOTE" as const, my_new_role: null, confirm: true as const, password: "x" };
    await act(async () => {
      await result.current.mutateAsync(body).catch(() => undefined);
    });
    expect(post).toHaveBeenCalledTimes(1);
    expect(invalidated()).toEqual([JSON.stringify(teamKeys.nominations(ORG))]);
    invalidate.mockClear();
    await act(async () => {
      await result.current.mutateAsync(body).catch(() => undefined);
    });
    expect(invalidate).not.toHaveBeenCalled();
  });

  it("créer : invalid_nomination et member_not_found rechargent membres et nominations ; DENY_PERMISSION aussi l'organisation", async () => {
    const { result } = renderHook(() => useCreateNomination(ORG), { wrapper: wrapperFor(client) });
    const body = { membership_id: M1, kind: "PROMOTE" as const, my_new_role: null, confirm: true as const, password: "x" };
    for (const [status, code] of [[400, "invalid_nomination"], [404, "member_not_found"]] as const) {
      invalidate.mockClear();
      vi.spyOn(apiClient, "post").mockRejectedValueOnce(coded(status, code));
      await act(async () => {
        await result.current.mutateAsync(body).catch(() => undefined);
      });
      expect(invalidated()).toEqual(expect.arrayContaining([JSON.stringify(teamKeys.nominations(ORG)), JSON.stringify(teamKeys.members(ORG))]));
    }
    invalidate.mockClear();
    vi.spyOn(apiClient, "post").mockRejectedValueOnce(coded(403, "DENY_PERMISSION"));
    await act(async () => {
      await result.current.mutateAsync(body).catch(() => undefined);
    });
    expect(invalidated()).toEqual(expect.arrayContaining([JSON.stringify(organizationKeys.internal(ORG))]));
  });

  it("créer, réseau coupé : rien n'est relancé ; les nominations sont rechargées au retour du réseau", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const { result, unmount } = renderHook(() => useCreateNomination(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ membership_id: M1, kind: "PROMOTE", my_new_role: null, confirm: true, password: "x" }).catch(() => undefined);
    });
    act(() => onlineManager.setOnline(false));
    expect(invalidate).not.toHaveBeenCalled();
    act(() => onlineManager.setOnline(true));
    await waitFor(() => expect(invalidated()).toEqual([JSON.stringify(teamKeys.nominations(ORG))]));
    // Abonnement retiré : une nouvelle bascule, puis le démontage, ne rechargent plus
    act(() => onlineManager.setOnline(false));
    act(() => onlineManager.setOnline(true));
    unmount();
    expect(invalidate).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("accepter (COMPLETED) : POST accept/ avec {confirm: true} sans mot de passe ; nominations, membres, organisation et profils rechargés", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: nomination(N1, { status: "COMPLETED" }) });
    const { result } = renderHook(() => useAcceptNomination(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync(N1);
    });
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/primary-admin-nominations/${N1}/accept/`, { confirm: true });
    expect(invalidated()).toEqual(
      expect.arrayContaining([
        JSON.stringify(teamKeys.nominations(ORG)),
        JSON.stringify(teamKeys.members(ORG)),
        JSON.stringify(teamKeys.awaiting(ORG)),
        JSON.stringify(organizationKeys.internal(ORG)),
        JSON.stringify(contextsKeys.all),
      ]),
    );
  });

  it("accepter, réseau coupé : au retour du réseau, nominations, membres, demandes à confirmer, organisation et profils rechargés", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(NETWORK);
    const { result } = renderHook(() => useAcceptNomination(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync(N1).catch(() => undefined);
    });
    expect(invalidate).not.toHaveBeenCalled();
    act(() => onlineManager.setOnline(false));
    act(() => onlineManager.setOnline(true));
    await waitFor(() =>
      expect(invalidated()).toEqual(
        [teamKeys.nominations(ORG), teamKeys.members(ORG), teamKeys.awaiting(ORG), organizationKeys.internal(ORG), contextsKeys.all].map((key) => JSON.stringify(key)),
      ),
    );
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("une mutation réussie n'attend pas le rechargement des listes", async () => {
    invalidate.mockImplementation(() => new Promise<void>(() => undefined));
    vi.spyOn(apiClient, "post").mockResolvedValue({ status: 204, data: "" });
    const decline = renderHook(() => useDeclineNomination(ORG), { wrapper: wrapperFor(client) });
    const cancel = renderHook(() => useCancelNomination(ORG), { wrapper: wrapperFor(client) });
    const create = renderHook(() => useCreateNomination(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await decline.result.current.mutateAsync(N1);
      await cancel.result.current.mutateAsync(N1);
      await create.result.current.mutateAsync({ membership_id: M1, kind: "PROMOTE", my_new_role: null, confirm: true, password: "x" });
    });
    expect(invalidate).toHaveBeenCalledTimes(3);
  });

  it("accepter (PENDING_REVIEW) : aucun rôle ne change, seules les nominations sont rechargées", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: nomination(N1, { status: "PENDING_REVIEW" }) });
    const { result } = renderHook(() => useAcceptNomination(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync(N1);
    });
    expect(invalidated()).toEqual([JSON.stringify(teamKeys.nominations(ORG))]);
  });

  it("refuser ou retirer mon acceptation : POST decline/ sans corps ; annuler : POST cancel/ sans corps", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 204, data: "" });
    const decline = renderHook(() => useDeclineNomination(ORG), { wrapper: wrapperFor(client) });
    const cancel = renderHook(() => useCancelNomination(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await decline.result.current.mutateAsync(N1);
      await cancel.result.current.mutateAsync(N2);
    });
    expect(post).toHaveBeenNthCalledWith(1, `accounts/organizations/${ORG}/primary-admin-nominations/${N1}/decline/`);
    expect(post).toHaveBeenNthCalledWith(2, `accounts/organizations/${ORG}/primary-admin-nominations/${N2}/cancel/`);
    expect(invalidated()).toEqual([JSON.stringify(teamKeys.nominations(ORG)), JSON.stringify(teamKeys.nominations(ORG))]);
  });

  it("nomination_not_pending, nomination_not_found (peut-être approuvée) : nominations, membres, organisation et profils rechargés ; last_effective_owner : membres aussi", async () => {
    const { result } = renderHook(() => useAcceptNomination(ORG), { wrapper: wrapperFor(client) });
    for (const [status, code] of [[409, "nomination_not_pending"], [404, "nomination_not_found"]] as const) {
      invalidate.mockClear();
      vi.spyOn(apiClient, "post").mockRejectedValueOnce(coded(status, code));
      await act(async () => {
        await result.current.mutateAsync(N1).catch(() => undefined);
      });
      expect(invalidated()).toEqual(
        [teamKeys.nominations(ORG), teamKeys.members(ORG), teamKeys.awaiting(ORG), organizationKeys.internal(ORG), contextsKeys.all].map((key) => JSON.stringify(key)),
      );
    }
    invalidate.mockClear();
    vi.spyOn(apiClient, "post").mockRejectedValueOnce(coded(409, "last_effective_owner"));
    await act(async () => {
      await result.current.mutateAsync(N1).catch(() => undefined);
    });
    expect(invalidated()).toEqual(expect.arrayContaining([JSON.stringify(teamKeys.members(ORG))]));
  });
});

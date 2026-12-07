import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { FollowState, OrganizationPageData } from "@/api/types";
import { followKeys, useFollowState, useFollowToggle, useFollowing, useNotifyPreference } from "./use-follows";
import { orgPageKeys } from "./use-organization-page";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const ORG = "11111111-1111-4111-8111-111111111111";
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const wrapperFor = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
const NOT_FOLLOWING: FollowState = { following: false, notify_posts: false, is_own_context: false };
const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

afterEach(() => vi.restoreAllMocks());

describe("useFollowState", () => {
  it("lit l'état du suivi de la cible", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: NOT_FOLLOWING });
    const { result } = renderHook(() => useFollowState("organization", ORG), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`follows/organization/${ORG}/`);
  });
});

describe("useFollowToggle", () => {
  it("bascule l'état tout de suite, puis aligne le compteur d'abonnés sur la réponse du serveur", async () => {
    const client = newClient();
    client.setQueryData(followKeys.state("organization", ORG), NOT_FOLLOWING);
    client.setQueryData(orgPageKeys.page(ORG), { followers_count: 12 } as OrganizationPageData);
    const reply = deferred<{ data: unknown }>();
    const put = vi.spyOn(apiClient, "put").mockReturnValue(reply.promise as never);
    const { result } = renderHook(() => useFollowToggle("organization", ORG), { wrapper: wrapperFor(client) });

    act(() => result.current.follow.mutate());
    await waitFor(() => expect(client.getQueryData<FollowState>(followKeys.state("organization", ORG))?.following).toBe(true));
    // Le compteur n'est jamais deviné
    expect(client.getQueryData<OrganizationPageData>(orgPageKeys.page(ORG))?.followers_count).toBe(12);

    reply.resolve({ data: { following: true, notify_posts: true, followers_count: 13 } });
    await waitFor(() => expect(client.getQueryData<OrganizationPageData>(orgPageKeys.page(ORG))?.followers_count).toBe(13));
    expect(put).toHaveBeenCalledWith(`follows/organization/${ORG}/`);
  });

  it("revient à l'état d'avant quand le serveur refuse (follow_limit_reached)", async () => {
    const client = newClient();
    client.setQueryData(followKeys.state("organization", ORG), NOT_FOLLOWING);
    vi.spyOn(apiClient, "put").mockRejectedValue({ response: { status: 409, data: { detail: "x", code: "follow_limit_reached" } } });
    const { result } = renderHook(() => useFollowToggle("organization", ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.follow.mutateAsync().catch(() => undefined);
    });
    expect(client.getQueryData<FollowState>(followKeys.state("organization", ORG))).toEqual(NOT_FOLLOWING);
  });

  it("ne plus suivre : DELETE puis compteur du serveur", async () => {
    const client = newClient();
    client.setQueryData(followKeys.state("organization", ORG), { following: true, notify_posts: true, is_own_context: false });
    client.setQueryData(orgPageKeys.page(ORG), { followers_count: 13 } as OrganizationPageData);
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: { following: false, followers_count: 12 } });
    const { result } = renderHook(() => useFollowToggle("organization", ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.unfollow.mutateAsync();
    });
    expect(del).toHaveBeenCalledWith(`follows/organization/${ORG}/`);
    expect(client.getQueryData<FollowState>(followKeys.state("organization", ORG))?.following).toBe(false);
    expect(client.getQueryData<OrganizationPageData>(orgPageKeys.page(ORG))?.followers_count).toBe(12);
  });

  it("un compteur null (cible non publique) ne remplace pas le compteur en cache", async () => {
    const client = newClient();
    client.setQueryData(orgPageKeys.page(ORG), { followers_count: 13 } as OrganizationPageData);
    vi.spyOn(apiClient, "delete").mockResolvedValue({ data: { following: false, followers_count: null } });
    const { result } = renderHook(() => useFollowToggle("organization", ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.unfollow.mutateAsync();
    });
    expect(client.getQueryData<OrganizationPageData>(orgPageKeys.page(ORG))?.followers_count).toBe(13);
  });
});

describe("useNotifyPreference", () => {
  it("PATCH notify_posts et annule l'affichage si le serveur refuse", async () => {
    const client = newClient();
    client.setQueryData(followKeys.state("organization", ORG), { following: true, notify_posts: true, is_own_context: false });
    const patch = vi.spyOn(apiClient, "patch").mockRejectedValue({ response: { status: 404, data: { detail: "x", code: "not_following" } } });
    const { result } = renderHook(() => useNotifyPreference("organization", ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync(false).catch(() => undefined);
    });
    expect(patch).toHaveBeenCalledWith(`follows/organization/${ORG}/`, { notify_posts: false });
    expect(client.getQueryData<FollowState>(followKeys.state("organization", ORG))?.notify_posts).toBe(true);
  });
});

describe("useFollowing", () => {
  it("lit la première page sans paramètre, puis ?page=2, sans doublon", async () => {
    const row = (id: string, available = true) => ({
      context_type: "ORGANIZATION",
      context_id: id,
      display_name: available ? "Atelier" : null,
      photo: null,
      org_type: null,
      notify_posts: true,
      followed_at: "2026-12-01T10:00:00Z",
      is_available: available,
    });
    const get = vi
      .spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { count: 3, next: "http://x/?page=2", previous: null, results: [row("a"), row("b", false)] } })
      .mockResolvedValueOnce({ data: { count: 3, next: null, previous: null, results: [row("b", false), row("c")] } });
    const { result } = renderHook(() => useFollowing(), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("follows/", { params: {} });
    expect(result.current.data?.items).toHaveLength(2);
    await act(async () => {
      await result.current.fetchNextPage();
    });
    expect(get).toHaveBeenLastCalledWith("follows/", { params: { page: 2 } });
    await waitFor(() => expect(result.current.data?.items.map((i) => i.context_id)).toEqual(["a", "b", "c"]));
  });
});

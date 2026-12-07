import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { FollowResult, FollowState, FollowTargetType, FollowedItem, OrganizationPageData, Paginated, UnfollowResult, Uuid } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { shouldRetryQuery } from "@/lib/errors";
import { orgPageKeys } from "@/hooks/use-organization-page";

// Suivi d'une organisation ou d'un prestataire (DEMO-A, contrat §2). Le suivi est toujours personnel (X-Context ignoré)
// et les réponses sont `private, no-store` : jamais de cache persistant.

export const followKeys = {
  all: ["follows"] as const,
  state: (type: FollowTargetType, id: Uuid) => [...followKeys.all, "state", type, id] as const,
  lists: () => [...followKeys.all, "list"] as const,
  list: (type?: FollowTargetType) => [...followKeys.lists(), type ?? "all"] as const,
};

export const followUrl = (type: FollowTargetType, id: Uuid) => `follows/${type}/${id}/`;

/** État du suivi pour la page (§2.3). Sans compte connecté, rien n'est demandé (la route exige un jeton). */
export function useFollowState(type: FollowTargetType, id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: followKeys.state(type, id ?? ""),
    queryFn: async () => (await apiClient.get<FollowState>(followUrl(type, id as Uuid))).data,
    enabled: isAuthenticated && !!id,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

/** Met à jour le compteur d'abonnés de la page en cache, si elle y est. */
function setFollowersCount(queryClient: QueryClient, type: FollowTargetType, id: Uuid, count: number | null | undefined) {
  if (type !== "organization" || typeof count !== "number") return;
  queryClient.setQueryData<OrganizationPageData>(orgPageKeys.page(id), (page) => (page ? { ...page, followers_count: count } : page));
}

interface Snapshot {
  previous: FollowState | undefined;
}

/**
 * Suivre / ne plus suivre. Mise à jour optimiste de l'état du bouton, annulée si le serveur refuse ; le compteur
 * d'abonnés, lui, n'est jamais deviné : il vient de la réponse. Les deux appels sont idempotents côté serveur.
 */
export function useFollowToggle(type: FollowTargetType, id: Uuid) {
  const queryClient = useQueryClient();
  const key = followKeys.state(type, id);

  const optimistic = (next: Partial<FollowState>) => async (): Promise<Snapshot> => {
    await queryClient.cancelQueries({ queryKey: key });
    const previous = queryClient.getQueryData<FollowState>(key);
    queryClient.setQueryData<FollowState>(key, { following: false, notify_posts: false, is_own_context: false, ...previous, ...next });
    return { previous };
  };
  const rollback = (_error: unknown, _vars: void, context?: Snapshot) => {
    if (context?.previous) queryClient.setQueryData(key, context.previous);
    else void queryClient.invalidateQueries({ queryKey: key });
  };
  const settle = () => void queryClient.invalidateQueries({ queryKey: followKeys.lists() });

  const follow = useMutation({
    mutationFn: async () => (await apiClient.put<FollowResult>(followUrl(type, id))).data,
    onMutate: optimistic({ following: true, notify_posts: true }),
    onError: rollback,
    onSuccess: (data) => {
      queryClient.setQueryData<FollowState>(key, (state) => ({
        is_own_context: false,
        ...state,
        following: true,
        notify_posts: data.notify_posts,
      }));
      setFollowersCount(queryClient, type, id, data.followers_count);
    },
    onSettled: settle,
  });

  const unfollow = useMutation({
    mutationFn: async () => (await apiClient.delete<UnfollowResult>(followUrl(type, id))).data,
    onMutate: optimistic({ following: false, notify_posts: false }),
    onError: rollback,
    onSuccess: (data) => setFollowersCount(queryClient, type, id, data.followers_count),
    onSettled: settle,
  });

  return { follow, unfollow };
}

type ListData = { pages: Paginated<FollowedItem>[]; pageParams: unknown[] };

/** Active ou coupe la notification « nouvelle publication » ; l'abonnement reste (§2.4). */
export function useNotifyPreference(type: FollowTargetType, id: Uuid) {
  const queryClient = useQueryClient();
  const key = followKeys.state(type, id);
  return useMutation({
    mutationFn: async (notify_posts: boolean) =>
      (await apiClient.patch<{ following: true; notify_posts: boolean }>(followUrl(type, id), { notify_posts })).data,
    onMutate: async (notify_posts) => {
      await queryClient.cancelQueries({ queryKey: key });
      const previous = queryClient.getQueryData<FollowState>(key);
      if (previous) queryClient.setQueryData<FollowState>(key, { ...previous, notify_posts });
      // Liste « Mes abonnements » : la ligne est aussi réalignée
      const lists = queryClient.getQueriesData<ListData>({ queryKey: followKeys.lists() });
      for (const [listKey, data] of lists) {
        if (!data) continue;
        queryClient.setQueryData<ListData>(listKey, {
          ...data,
          pages: data.pages.map((p) => ({
            ...p,
            results: p.results.map((row) => (row.context_id === id ? { ...row, notify_posts } : row)),
          })),
        });
      }
      return { previous, lists };
    },
    onError: (_error, _value, context) => {
      if (context?.previous) queryClient.setQueryData(key, context.previous);
      for (const [listKey, data] of context?.lists ?? []) queryClient.setQueryData(listKey, data);
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: key });
    },
  });
}

/** « Mes abonnements » (§2.5), 20 par page. */
export function useFollowing(type?: FollowTargetType) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: followKeys.list(type),
    queryFn: async ({ pageParam }) =>
      (
        await apiClient.get<Paginated<FollowedItem>>("follows/", {
          params: { ...(type ? { type } : {}), ...(pageParam > 1 ? { page: pageParam } : {}) },
        })
      ).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => {
      const seen = new Set<string>();
      const items = data.pages
        .flatMap((page) => page.results)
        .filter((row) => {
          const k = `${row.context_type}:${row.context_id}`;
          return !seen.has(k) && !!seen.add(k);
        });
      return { items, count: data.pages[0]?.count ?? items.length };
    },
  });
}

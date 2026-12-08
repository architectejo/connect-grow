import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { Paginated, SocialConnectBody, SocialConnection, SocialOptions, SocialPost, SocialPostStatus, Uuid } from "@/api/types";
import { shouldRetryQuery } from "@/lib/errors";

export const socialKeys = {
  connection: (orgId: Uuid) => ["social", orgId, "connection"] as const,
  posts: (orgId: Uuid, status: SocialPostStatus | "", page: number) => ["social", orgId, "posts", status, page] as const,
  postsAll: (orgId: Uuid) => ["social", orgId, "posts"] as const,
};

const base = (orgId: Uuid) => `social/organizations/${orgId}/`;

export function useSocialConnection(orgId: Uuid | undefined) {
  return useQuery({
    queryKey: socialKeys.connection(orgId ?? ""),
    queryFn: async () => (await apiClient.get<SocialConnection>(`${base(orgId!)}connection/`)).data,
    enabled: !!orgId,
    gcTime: 0,
    retry: shouldRetryQuery,
  });
}

export function useConnectSocial(orgId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: SocialConnectBody) => (await apiClient.put<SocialConnection>(`${base(orgId)}connection/`, body)).data,
    onSuccess: (data) => qc.setQueryData(socialKeys.connection(orgId), data),
  });
}

export function useUpdateSocialOptions(orgId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (options: Partial<SocialOptions>) => (await apiClient.patch<SocialConnection>(`${base(orgId)}connection/`, options)).data,
    onSuccess: (data) => qc.setQueryData(socialKeys.connection(orgId), data),
  });
}

export function useDisconnectSocial(orgId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await apiClient.delete(`${base(orgId)}connection/`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["social", orgId] }),
  });
}

export function useSocialPosts(orgId: Uuid | undefined, status: SocialPostStatus | "", page: number, enabled = true) {
  return useQuery({
    queryKey: socialKeys.posts(orgId ?? "", status, page),
    queryFn: async () =>
      (await apiClient.get<Paginated<SocialPost>>(`${base(orgId!)}posts/`, { params: { ...(status ? { status } : {}), ...(page > 1 ? { page } : {}) } })).data,
    enabled: !!orgId && enabled,
    gcTime: 0,
    placeholderData: keepPreviousData,
    retry: shouldRetryQuery,
  });
}

export function useRetrySocialPost(orgId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (postId: Uuid) => (await apiClient.post<SocialPost>(`${base(orgId)}posts/${postId}/retry/`)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: socialKeys.postsAll(orgId) }),
  });
}

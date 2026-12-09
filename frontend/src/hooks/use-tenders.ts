import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isUuid } from "@/lib/organization-filter";
import apiClient from "@/api/client";
import type {
  ManagedTender,
  OpenedSubmission,
  Paginated,
  TenderBody,
  TenderCard,
  TenderDetail,
  TenderFilters,
  TenderSubmission,
  Uuid,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { apiErrorCode, httpStatus, shouldRetryQuery } from "@/lib/errors";
import { bidFormData, sealedInfo, type BidDraft } from "@/lib/recruitment";

/**
 * Clés React Query. Appels publics : survivent au changement de profil. `bidder` : soumissions du profil actif
 * (X-Context), réinitialisées avec lui (lib/active-context). `org` : espace de l'organisation émettrice (chemin).
 */
export const tenderKeys = {
  all: ["tenders"] as const,
  list: (filters: TenderFilters) => ["tenders", "list", filters] as const,
  detail: (id: Uuid) => ["tenders", "detail", id] as const,
  mySubmission: (tenderId: Uuid) => ["tenders", "bidder", "submission", tenderId] as const,
  mySubmissions: ["tenders", "bidder", "mine"] as const,
  orgTenders: (orgId: Uuid) => ["tenders", "org", orgId, "tenders"] as const,
  orgSubmissions: (orgId: Uuid, tenderId: Uuid) => ["tenders", "org", orgId, "submissions", tenderId] as const,
};

const PUBLIC_STALE_TIME = 60 * 1000;

const cleanParams = (filters: object) => Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== undefined && v !== ""));
const nextPage = <T,>(last: Paginated<T>, pages: Paginated<T>[]) => (last.next ? pages.length + 1 : undefined);
function dedupe<T extends { id: Uuid }>(pages: Paginated<T>[]): T[] {
  const seen = new Set<Uuid>();
  return pages.flatMap((p) => p.results).filter((item) => !seen.has(item.id) && !!seen.add(item.id));
}

// --- Lectures publiques ---

export function useTenders(filters: TenderFilters) {
  const organization = filters.organization ?? "";
  return useInfiniteQuery({
    queryKey: tenderKeys.list(filters),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<TenderCard>>("tenders/", { params: { ...cleanParams(filters), ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !organization || isUuid(organization),
    staleTime: PUBLIC_STALE_TIME,
    retry: shouldRetryQuery,
    select: (data) => ({ tenders: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

export function useTender(id: Uuid | undefined) {
  return useQuery({
    queryKey: tenderKeys.detail(id ?? ""),
    queryFn: async () => (await apiClient.get<TenderDetail>(`tenders/${id}/`)).data,
    enabled: !!id,
    staleTime: 30 * 1000,
    retry: shouldRetryQuery,
  });
}

// --- Soumissionnaire (profil actif, X-Context) ---

/** Soumission du profil actif ; `null` s'il n'en a pas (404 submission_not_found). `enabled` faux en profil personnel. */
export function useMySubmission(tenderId: Uuid | undefined, enabled = true) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: tenderKeys.mySubmission(tenderId ?? ""),
    queryFn: async () => {
      try {
        return (await apiClient.get<TenderSubmission>(`tenders/${tenderId}/my-submission/`)).data;
      } catch (error) {
        if (httpStatus(error) === 404 && apiErrorCode(error) === "submission_not_found") return null;
        throw error;
      }
    },
    enabled: !!tenderId && isAuthenticated && enabled,
    staleTime: 0,
    gcTime: 0,
    retry: shouldRetryQuery,
  });
}

/**
 * Dépôt (201) ou remplacement (200) d'une soumission, multipart. Jamais relancé automatiquement ni mis en file hors
 * ligne : le document doit être re-sélectionné après un échec réseau. L'accusé de réception n'est affiché qu'après la
 * réponse du serveur.
 */
export function useSubmitBid(tenderId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (draft: BidDraft) => {
      const response = await apiClient.post<TenderSubmission>(`tenders/${tenderId}/submissions/`, bidFormData(draft));
      return { submission: response.data, replaced: response.status === 200 };
    },
    onSuccess: ({ submission }) => {
      queryClient.setQueryData(tenderKeys.mySubmission(tenderId), submission);
      void queryClient.invalidateQueries({ queryKey: tenderKeys.mySubmissions });
    },
    onError: (error) => {
      // Clôture ou annulation entre-temps : la fiche se relit
      if (httpStatus(error) === 409) void queryClient.invalidateQueries({ queryKey: tenderKeys.detail(tenderId) });
    },
  });
}

/** Retrait avant la clôture (204). Après : 409 tender_closed. */
export function useWithdrawBid(tenderId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async () => {
      await apiClient.delete(`tenders/${tenderId}/my-submission/`);
    },
    onSuccess: () => {
      queryClient.setQueryData(tenderKeys.mySubmission(tenderId), null);
      void queryClient.invalidateQueries({ queryKey: tenderKeys.mySubmissions });
    },
    onError: (error) => {
      if (httpStatus(error) === 409) void queryClient.invalidateQueries({ queryKey: tenderKeys.detail(tenderId) });
    },
  });
}

export function useMySubmissions() {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: tenderKeys.mySubmissions,
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<TenderSubmission>>("tenders/submissions/mine/", { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    gcTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

// --- Organisation émettrice (chemin) ---

export function useOrgTenders(orgId: Uuid | undefined, enabled = true) {
  return useInfiniteQuery({
    queryKey: tenderKeys.orgTenders(orgId ?? ""),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<ManagedTender>>(`tenders/organizations/${orgId}/tenders/`, { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!orgId && enabled,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

export function useOrgTender(orgId: Uuid | undefined, tenderId: Uuid | undefined) {
  return useQuery({
    queryKey: ["tenders", "org", orgId ?? "", "tender", tenderId ?? ""],
    queryFn: async () => (await apiClient.get<ManagedTender>(`tenders/organizations/${orgId}/tenders/${tenderId}/`)).data,
    enabled: !!orgId && !!tenderId,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

function useInvalidateOrgTenders(orgId: Uuid) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["tenders", "org", orgId] });
    void queryClient.invalidateQueries({ queryKey: ["tenders", "list"] });
  };
}

export function useCreateTender(orgId: Uuid) {
  const invalidate = useInvalidateOrgTenders(orgId);
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (body: TenderBody) => (await apiClient.post<ManagedTender>(`tenders/organizations/${orgId}/tenders/`, body)).data,
    onSuccess: invalidate,
  });
}

export function useUpdateTender(orgId: Uuid) {
  const invalidate = useInvalidateOrgTenders(orgId);
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async ({ id, body }: { id: Uuid; body: TenderBody }) =>
      (await apiClient.patch<ManagedTender>(`tenders/organizations/${orgId}/tenders/${id}/`, body)).data,
    onSuccess: invalidate,
  });
}

export function useCancelTender(orgId: Uuid) {
  const invalidate = useInvalidateOrgTenders(orgId);
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (id: Uuid) => (await apiClient.post<ManagedTender>(`tenders/organizations/${orgId}/tenders/${id}/cancel/`)).data,
    onSuccess: invalidate,
    onError: invalidate,
  });
}

/**
 * Soumissions d'un appel : avant la clôture le serveur répond `403 submissions_sealed` avec le NOMBRE seulement.
 * Ce refus n'est pas une panne : il est lu par `sealedInfo(query.error)` et n'est jamais relancé.
 */
export function useOrgSubmissions(orgId: Uuid | undefined, tenderId: Uuid | undefined, enabled = true) {
  return useInfiniteQuery({
    queryKey: tenderKeys.orgSubmissions(orgId ?? "", tenderId ?? ""),
    queryFn: async ({ pageParam }) =>
      (
        await apiClient.get<Paginated<OpenedSubmission>>(`tenders/organizations/${orgId}/tenders/${tenderId}/submissions/`, {
          params: pageParam > 1 ? { page: pageParam } : {},
        })
      ).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!orgId && !!tenderId && enabled,
    staleTime: 0,
    gcTime: 0,
    retry: (count, error) => (sealedInfo(error) ? false : shouldRetryQuery(count, error)),
    select: (data) => ({ submissions: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

export function useAwardTender(orgId: Uuid, tenderId: Uuid) {
  const invalidate = useInvalidateOrgTenders(orgId);
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (body: { submission_id: Uuid; publish_winner: boolean }) =>
      (await apiClient.post<ManagedTender>(`tenders/organizations/${orgId}/tenders/${tenderId}/award/`, body)).data,
    onSuccess: invalidate,
    onError: invalidate,
  });
}

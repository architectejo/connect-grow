import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isUuid } from "@/lib/organization-filter";
import apiClient from "@/api/client";
import type {
  CampaignCard,
  CampaignDetail,
  CampaignFormValues,
  Donation,
  DonationBody,
  ManagedCampaign,
  ManagedDonation,
  Paginated,
  Uuid,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { useTracked } from "@/hooks/use-billing";
import { usePaidMutation } from "@/hooks/use-paid-mutation";
import { campaignRequestBody, donationNeedsPolling } from "@/lib/giving";
import { shouldRetryQuery } from "@/lib/errors";

/**
 * Clés React Query. Le catalogue public (`list`, `detail`) survit au changement de profil ; l'espace de l'ONG (`manage`)
 * dépend du profil actif et est réinitialisé avec lui (lib/active-context). Les dons sont personnels : jamais sous `manage`.
 */
export const campaignKeys = {
  all: ["campaigns"] as const,
  list: (status: string, organization: string) => ["campaigns", "list", status, organization] as const,
  detail: (id: Uuid) => ["campaigns", "detail", id] as const,
  donation: (id: Uuid) => ["campaigns", "donation", id] as const,
  donations: ["campaigns", "donations"] as const,
  manageAll: ["campaigns", "manage"] as const,
  manageList: (status: string) => ["campaigns", "manage", "list", status] as const,
  manageDetail: (id: Uuid) => ["campaigns", "manage", "detail", id] as const,
  manageDonations: (id: Uuid, status: string) => ["campaigns", "manage", "donations", id, status] as const,
};

const PUBLIC_STALE_TIME = 30 * 1000;

const nextPage = <T,>(last: Paginated<T>, pages: Paginated<T>[]) => (last.next ? pages.length + 1 : undefined);
const params = (page: number, extra: Record<string, string> = {}) => ({ ...Object.fromEntries(Object.entries(extra).filter(([, v]) => v)), ...(page > 1 ? { page } : {}) });

function dedupe<T extends { id: Uuid }>(pages: Paginated<T>[]): T[] {
  const seen = new Set<Uuid>();
  return pages.flatMap((p) => p.results).filter((item) => !seen.has(item.id) && !!seen.add(item.id));
}

// --- Lectures publiques ---

export function useCampaigns(status: "active" | "closed" = "active", organization = "") {
  return useInfiniteQuery({
    queryKey: campaignKeys.list(status, organization),
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<CampaignCard>>("campaigns/", { params: params(pageParam, { status, organization }) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !organization || isUuid(organization),
    staleTime: PUBLIC_STALE_TIME,
    retry: shouldRetryQuery,
    select: (data) => ({ campaigns: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

export function useCampaign(id: Uuid | undefined) {
  return useQuery({
    queryKey: campaignKeys.detail(id ?? ""),
    queryFn: async () => (await apiClient.get<CampaignDetail>(`campaigns/${id}/`)).data,
    enabled: !!id,
    staleTime: 15 * 1000, // la jauge bouge
    retry: shouldRetryQuery,
  });
}

// --- Dons (connecté, à titre personnel) ---

/** Don : montant libre, jamais « réussi » avant que le serveur ne confirme (relecture du don par `useDonationTracking`). */
export function useCreateDonation(campaignId: Uuid) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: campaignKeys.detail(campaignId) });
    void queryClient.invalidateQueries({ queryKey: campaignKeys.donations });
  };
  return usePaidMutation<DonationBody, Donation>(`campaigns/${campaignId}/donations/`, { onDone: refresh, onRefused: () => void queryClient.invalidateQueries({ queryKey: campaignKeys.detail(campaignId) }) });
}

/** Suivi d'un don : relecture du serveur tant qu'il est en attente de paiement, 10 minutes au plus. */
export const useDonationTracking = (id: Uuid) => useTracked<Donation>(campaignKeys.donation(id), `campaigns/donations/${id}/`, donationNeedsPolling);

export function useMyDonations() {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: [...campaignKeys.donations, "mine"],
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<Donation>>("campaigns/donations/", { params: params(pageParam) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

// --- Espace de l'ONG (profil actif) ---

export function useManagedCampaigns(status: string, enabled = true) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: campaignKeys.manageList(status),
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<ManagedCampaign>>("campaigns/manage/", { params: params(pageParam, { status }) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

export function useManagedCampaign(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: campaignKeys.manageDetail(id ?? ""),
    queryFn: async () => (await apiClient.get<ManagedCampaign>(`campaigns/manage/${id}/`)).data,
    enabled: !!id && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

/** Dons reçus : propriétaire et administrateur seulement (403 pour les autres rôles). Anonymes : `donor` est `null`. */
export function useManagedDonations(id: Uuid | undefined, status = "CONFIRMED", enabled = true) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: campaignKeys.manageDonations(id ?? "", status),
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<ManagedDonation>>(`campaigns/manage/${id}/donations/`, { params: params(pageParam, { status }) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!id && enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => ({ donations: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

/** Après une écriture : la fiche gérée, la liste et la fiche publique sont relues. */
function useAfterWrite() {
  const queryClient = useQueryClient();
  return (campaign?: ManagedCampaign) => {
    if (campaign) queryClient.setQueryData(campaignKeys.manageDetail(campaign.id), campaign);
    void queryClient.invalidateQueries({ queryKey: campaignKeys.manageAll });
    void queryClient.invalidateQueries({ queryKey: ["campaigns", "list"] });
    if (campaign) void queryClient.invalidateQueries({ queryKey: campaignKeys.detail(campaign.id) });
  };
}

export function useCreateCampaign() {
  const afterWrite = useAfterWrite();
  return useMutation({
    networkMode: "always", // jamais en pause puis envoyée au retour du réseau, au nom du profil actif du moment
    mutationFn: async (values: Partial<CampaignFormValues>) => (await apiClient.post<ManagedCampaign>("campaigns/manage/", campaignRequestBody(values))).data,
    onSuccess: afterWrite,
  });
}

export function useUpdateCampaign(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (values: Partial<CampaignFormValues>) => (await apiClient.patch<ManagedCampaign>(`campaigns/manage/${id}/`, campaignRequestBody(values))).data,
    onSuccess: afterWrite,
  });
}

/**
 * Retrait de la photo, seul dans la demande : le serveur l'accepte alors même après la clôture par l'ONG ou à l'échéance.
 * Le fichier est effacé : jamais mis en pause pour partir plus tard. Refus : la campagne est relue, le personnel a pu la suspendre.
 */
export function useRemoveCampaignPhoto(id: Uuid) {
  const queryClient = useQueryClient();
  const afterWrite = useAfterWrite();
  return useMutation({
    networkMode: "always",
    mutationFn: async () => (await apiClient.patch<ManagedCampaign>(`campaigns/manage/${id}/`, { image: null })).data,
    onSuccess: afterWrite,
    onError: () => void queryClient.invalidateQueries({ queryKey: campaignKeys.manageDetail(id) }),
  });
}

export function usePublishCampaign(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async () => (await apiClient.post<ManagedCampaign>(`campaigns/manage/${id}/publish/`)).data,
    onSuccess: afterWrite,
  });
}

export function useCloseCampaign(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async () => (await apiClient.post<ManagedCampaign>(`campaigns/manage/${id}/close/`)).data,
    onSuccess: afterWrite,
  });
}

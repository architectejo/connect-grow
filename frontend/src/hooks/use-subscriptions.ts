import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient, { unwrapList } from "@/api/client";
import type {
  ManagedServicePlan,
  ManagedSubscriber,
  Paginated,
  ServicePlan,
  ServicePlanBody,
  ServiceSubscription,
  SubscriptionPaymentBody,
  Uuid,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { useTracked } from "@/hooks/use-billing";
import { usePaidMutation } from "@/hooks/use-paid-mutation";
import { shouldRetryQuery } from "@/lib/errors";
import { subscriptionNeedsPolling } from "@/lib/giving";

/**
 * Clés React Query. Les formules publiques survivent au changement de profil ; l'espace du prestataire ou de l'organisation
 * (`manage`) dépend du profil actif et est réinitialisé avec lui (lib/active-context). Mes abonnements sont personnels.
 */
export const subscriptionKeys = {
  all: ["subscriptions"] as const,
  ownerPlans: (type: string, id: string) => ["subscriptions", "plans", type, id] as const,
  plan: (id: Uuid) => ["subscriptions", "plan", id] as const,
  mineAll: ["subscriptions", "mine"] as const,
  mine: (status: string) => ["subscriptions", "mine", "list", status] as const,
  subscription: (id: Uuid) => ["subscriptions", "mine", "detail", id] as const,
  manageAll: ["subscriptions", "manage"] as const,
  managePlans: ["subscriptions", "manage", "plans"] as const,
  managePlan: (id: Uuid) => ["subscriptions", "manage", "plan", id] as const,
  subscribers: (id: Uuid, status: string) => ["subscriptions", "manage", "subscribers", id, status] as const,
};

const nextPage = <T,>(last: Paginated<T>, pages: Paginated<T>[]) => (last.next ? pages.length + 1 : undefined);
const pageParams = (page: number, extra: Record<string, string> = {}) => ({ ...Object.fromEntries(Object.entries(extra).filter(([, v]) => v)), ...(page > 1 ? { page } : {}) });

function dedupe<T extends { id: Uuid }>(pages: Paginated<T>[]): T[] {
  const seen = new Set<Uuid>();
  return pages.flatMap((p) => p.results).filter((item) => !seen.has(item.id) && !!seen.add(item.id));
}

// --- Lectures publiques ---

/**
 * Formules actives d'un propriétaire public, du moins cher au plus cher. Le serveur ne fournit aucune vitrine globale.
 * Une seule page suffit : 100 est le plafond de l'API (`API_MAX_PAGE_SIZE`) et celui des formules par propriétaire.
 */
export function useOwnerPlans(ownerType: string | undefined, ownerId: string | undefined) {
  return useQuery({
    queryKey: subscriptionKeys.ownerPlans(ownerType ?? "", ownerId ?? ""),
    queryFn: async () =>
      unwrapList<ServicePlan>((await apiClient.get("subscriptions/plans/", { params: { owner_type: ownerType, owner_id: ownerId, page_size: 100 } })).data),
    enabled: !!ownerType && !!ownerId,
    staleTime: 30 * 1000,
    retry: shouldRetryQuery,
  });
}

export function useServicePlan(id: Uuid | undefined) {
  return useQuery({
    queryKey: subscriptionKeys.plan(id ?? ""),
    queryFn: async () => (await apiClient.get<ServicePlan>(`subscriptions/plans/${id}/`)).data,
    enabled: !!id,
    staleTime: 30 * 1000,
    retry: shouldRetryQuery,
  });
}

// --- Abonné (connecté, à titre personnel) ---

/** Souscription : le prix vient de la formule (le serveur refuse tout montant envoyé), jamais « actif » avant la confirmation. */
export function useSubscribe(planId: Uuid) {
  const queryClient = useQueryClient();
  return usePaidMutation<SubscriptionPaymentBody, ServiceSubscription>(`subscriptions/plans/${planId}/subscribe/`, {
    onDone: () => void queryClient.invalidateQueries({ queryKey: subscriptionKeys.mineAll }),
    onRefused: () => void queryClient.invalidateQueries({ queryKey: subscriptionKeys.mineAll }),
  });
}

/** Renouvellement : un nouveau paiement demandé à l'abonné, jamais de prélèvement automatique. */
export function useRenewSubscription(id: Uuid) {
  const queryClient = useQueryClient();
  const refresh = () => void queryClient.invalidateQueries({ queryKey: subscriptionKeys.mineAll });
  return usePaidMutation<SubscriptionPaymentBody, ServiceSubscription>(`subscriptions/mine/${id}/renew/`, { onDone: refresh, onRefused: refresh });
}

export function useCancelSubscription(id: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => (await apiClient.post<ServiceSubscription>(`subscriptions/mine/${id}/cancel/`)).data,
    onSuccess: (subscription) => {
      queryClient.setQueryData(subscriptionKeys.subscription(id), subscription);
      void queryClient.invalidateQueries({ queryKey: subscriptionKeys.mineAll });
    },
  });
}

/** Suivi d'un abonnement : relecture tant qu'une période attend la confirmation du serveur, 10 minutes au plus. */
export const useSubscriptionTracking = (id: Uuid) =>
  useTracked<ServiceSubscription>(subscriptionKeys.subscription(id), `subscriptions/mine/${id}/`, subscriptionNeedsPolling);

export function useMySubscriptions(status = "") {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: subscriptionKeys.mine(status),
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<ServiceSubscription>>("subscriptions/mine/", { params: pageParams(pageParam, { status }) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

// --- Espace du prestataire ou de l'organisation (profil actif) ---

export function useManagedPlans(enabled = true) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: subscriptionKeys.managePlans,
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<ManagedServicePlan>>("subscriptions/manage/plans/", { params: pageParams(pageParam) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

export function useManagedPlan(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: subscriptionKeys.managePlan(id ?? ""),
    queryFn: async () => (await apiClient.get<ManagedServicePlan>(`subscriptions/manage/plans/${id}/`)).data,
    enabled: !!id && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

/** Abonnés d'une formule, de façon agrégée : nom d'affichage et statut, jamais de coordonnées. */
export function usePlanSubscribers(id: Uuid | undefined, status = "", enabled = true) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: subscriptionKeys.subscribers(id ?? "", status),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<ManagedSubscriber>>(`subscriptions/manage/plans/${id}/subscribers/`, { params: pageParams(pageParam, { status }) })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!id && enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => ({ subscribers: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

function useAfterPlanWrite() {
  const queryClient = useQueryClient();
  return (plan?: ManagedServicePlan) => {
    if (plan) queryClient.setQueryData(subscriptionKeys.managePlan(plan.id), plan);
    void queryClient.invalidateQueries({ queryKey: subscriptionKeys.managePlans });
    void queryClient.invalidateQueries({ queryKey: ["subscriptions", "plans"] });
    if (plan) void queryClient.invalidateQueries({ queryKey: subscriptionKeys.plan(plan.id) });
  };
}

export function useCreatePlan() {
  const afterWrite = useAfterPlanWrite();
  return useMutation({
    networkMode: "always", // jamais en pause puis envoyée au retour du réseau, au nom du profil actif du moment
    mutationFn: async (body: Partial<ServicePlanBody>) => (await apiClient.post<ManagedServicePlan>("subscriptions/manage/plans/", body)).data,
    onSuccess: afterWrite,
  });
}

export function useUpdatePlan(id: Uuid) {
  const afterWrite = useAfterPlanWrite();
  return useMutation({
    mutationFn: async (body: Partial<ServicePlanBody> & { is_active?: boolean }) =>
      (await apiClient.patch<ManagedServicePlan>(`subscriptions/manage/plans/${id}/`, body)).data,
    onSuccess: afterWrite,
  });
}

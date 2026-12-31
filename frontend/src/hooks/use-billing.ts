import { useCallback, useEffect, useRef, useState } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient, { unwrapList } from "@/api/client";
import type {
  EntitlementSummary,
  Paginated,
  Payment,
  Plan,
  Promotion,
  PromotionBody,
  PromotionPackage,
  Purchase,
  PurchaseBody,
  SponsoredResponse,
  Uuid,
  PromotionTarget,
  PromotionTargetType,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import {
  POLL_MAX_MS,
  keepsIdempotencyKey,
  newIdempotencyKey,
  openObjectPath,
  pollInterval,
  promotionNeedsPolling,
  purchaseNeedsPolling,
} from "@/lib/billing";
import { activeContextHeader } from "@/lib/active-context";
import { CONTEXT_HEADER, contextHeaderValue } from "@/lib/context-header";
import { QUOTA_SUMMARY_KEY, quotaDenial } from "@/lib/quota";
import { shouldRetryQuery } from "@/lib/errors";

/** Catalogue public (jamais réinitialisé au changement de profil). */
export const catalogKeys = {
  plans: ["catalog", "plans"] as const,
  packages: ["catalog", "promotion-packages"] as const,
  sponsored: (surface: string, city: string, commune: string, category: string, exclude: string) =>
    ["catalog", "sponsored", surface, city, commune, category, exclude] as const,
};

/** Données du profil actif : en mémoire seulement, réinitialisées au changement de profil (lib/active-context). */
export const billingKeys = {
  all: ["billing"] as const,
  summary: QUOTA_SUMMARY_KEY,
  payments: ["billing", "payments"] as const,
  promotions: ["billing", "promotions"] as const,
  purchase: (id: Uuid) => ["billing", "purchase", id] as const,
  promotion: (id: Uuid) => ["billing", "promotion", id] as const,
  target: (type: string, id: Uuid) => ["billing", "promotion-target", type, id] as const,
};

const CATALOG_STALE_TIME = 60 * 1000;

export function usePlans() {
  return useQuery({
    queryKey: catalogKeys.plans,
    queryFn: async () => unwrapList<Plan>((await apiClient.get("entitlements/plans/", { params: { page_size: 100 } })).data),
    staleTime: CATALOG_STALE_TIME,
    retry: shouldRetryQuery,
  });
}

export function usePromotionPackages() {
  return useQuery({
    queryKey: catalogKeys.packages,
    queryFn: async () => unwrapList<PromotionPackage>((await apiClient.get("promotions/packages/", { params: { page_size: 100 } })).data),
    staleTime: CATALOG_STALE_TIME,
    retry: shouldRetryQuery,
  });
}

/** Emplacements sponsorisés : liste séparée du classement organique. Un échec n'affiche rien et ne gêne pas la recherche. */
export function useSponsored(params: {
  /** Page qui affiche les emplacements ; sans valeur : la marketplace. */
  surface?: "events" | "jobs" | "campaigns";
  city?: string;
  commune?: string;
  category?: string;
  exclude: Uuid[];
  enabled: boolean;
}) {
  const exclude = params.exclude.join(",");
  return useQuery({
    queryKey: catalogKeys.sponsored(params.surface ?? "", params.city ?? "", params.commune ?? "", params.category ?? "", exclude),
    queryFn: async () =>
      (
        await apiClient.get<SponsoredResponse>("promotions/sponsored/", {
          params: {
            ...(params.surface ? { surface: params.surface } : {}),
            ...(params.city ? { city: params.city } : {}),
            ...(params.commune ? { commune: params.commune } : {}),
            ...(params.category ? { category: params.category } : {}),
            ...(exclude ? { exclude } : {}),
          },
        })
      ).data,
    enabled: params.enabled,
    staleTime: CATALOG_STALE_TIME,
    retry: false,
  });
}

/** Cible tenue par un autre domaine que les offres et les organisations (événement, offre d'emploi, campagne) : titre, lieu, date. */
export function usePromotionTarget(type: PromotionTargetType, id: Uuid, enabled: boolean) {
  return useQuery({
    queryKey: billingKeys.target(type, id),
    queryFn: async () => (await apiClient.get<PromotionTarget>(`promotions/targets/${type.toLowerCase()}/${id}/`)).data,
    enabled,
    retry: shouldRetryQuery,
  });
}

/**
 * Droits et usage du profil actif, ou d'une organisation nommée (`organizationId`, écran lu par son chemin : le profil
 * actif peut être un autre). Cache court : un achat confirmé relève la limite sans rechargement de l'application.
 */
export function useEntitlementSummary(enabled = true, organizationId?: Uuid) {
  const { isAuthenticated } = useAuth();
  const header = organizationId ? contextHeaderValue({ type: "ORGANIZATION", id: organizationId }) : undefined;
  return useQuery({
    queryKey: organizationId ? [...billingKeys.summary, organizationId] : billingKeys.summary,
    queryFn: async () =>
      (await apiClient.get<EntitlementSummary>("entitlements/summary/", header ? { headers: { [CONTEXT_HEADER]: header } } : undefined)).data,
    // Identifiant que le serveur refuserait : ne surtout pas lire à la place les droits du profil actif
    enabled: enabled && isAuthenticated && (!organizationId || !!header),
    staleTime: 10_000,
    retry: shouldRetryQuery,
  });
}

function useBillingList<T extends { id: Uuid }>(queryKey: readonly unknown[], url: string, enabled: boolean) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey,
    queryFn: async ({ pageParam }) => (await apiClient.get<Paginated<T>>(url, { params: pageParam > 1 ? { page: pageParam } : undefined })).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => {
      const seen = new Set<Uuid>();
      return data.pages.flatMap((page) => page.results).filter((item) => !seen.has(item.id) && !!seen.add(item.id));
    },
  });
}

export const usePayments = (enabled = true) => useBillingList<Payment>(billingKeys.payments, "payments/payments/", enabled);
export const usePromotions = (enabled = true) => useBillingList<Promotion>(billingKeys.promotions, "promotions/", enabled);

/**
 * Suivi d'un achat ou d'une promotion : relecture du serveur tant que l'état n'est pas final, 10 minutes au plus.
 * `timedOut` : le suivi automatique s'est arrêté ; `resume` relit et repart pour une nouvelle fenêtre.
 */
export function useTracked<T>(queryKey: readonly unknown[], url: string, needsPolling: (data: T | undefined) => boolean) {
  const { isAuthenticated } = useAuth();
  const [windowStart, setWindowStart] = useState(0);
  const [expired, setExpired] = useState(false);

  useEffect(() => {
    setExpired(false);
    const timer = window.setTimeout(() => setExpired(true), POLL_MAX_MS);
    return () => window.clearTimeout(timer);
  }, [url, windowStart]);

  const query = useQuery({
    queryKey,
    queryFn: async () => (await apiClient.get<T>(url)).data,
    enabled: isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    refetchInterval: (q) => pollInterval(needsPolling(q.state.data as T | undefined), q.state.error, expired),
  });

  const { refetch } = query;
  const resume = useCallback(() => {
    setWindowStart((n) => n + 1);
    void refetch();
  }, [refetch]);

  return { query, timedOut: expired && needsPolling(query.data), resume };
}

export const usePurchaseTracking = (id: Uuid) => useTracked<Purchase>(billingKeys.purchase(id), `entitlements/purchases/${id}/`, purchaseNeedsPolling);
export const usePromotionTracking = (id: Uuid) => useTracked<Promotion>(billingKeys.promotion(id), `promotions/${id}/`, promotionNeedsPolling);

/**
 * Achat payant. Une clé d'idempotence par intention (profil et corps identiques) : conservée tant que l'issue est inconnue
 * (réseau coupé, 429, 5xx) pour rejouer sans double débit ; abandonnée après une réponse définitive.
 * La clé et le corps (qui porte le numéro) ne vivent que dans la mémoire du composant ; `gcTime: 0` retire la mutation du
 * cache dès que l'écran est quitté. Jamais de relance automatique ni de mise en file hors ligne.
 */
function useCreatePaid<TBody, TResult extends { id: Uuid }>(url: string) {
  const queryClient = useQueryClient();
  const intent = useRef<{ fingerprint: string; key: string } | null>(null);

  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (body: TBody) => {
      const fingerprint = JSON.stringify([activeContextHeader() ?? "", body]);
      if (intent.current?.fingerprint !== fingerprint) intent.current = { fingerprint, key: newIdempotencyKey() };
      return (await apiClient.post<TResult>(url, body, { headers: { "Idempotency-Key": intent.current.key } })).data;
    },
    onSuccess: () => {
      intent.current = null;
      void queryClient.invalidateQueries({ queryKey: billingKeys.all });
    },
    onError: (error) => {
      if (!keepsIdempotencyKey(error)) intent.current = null;
      // Objet déjà ouvert, ou quota atteint (onglet périmé) : les lectures se réalignent sur le serveur
      if (openObjectPath(error) || quotaDenial(error)) void queryClient.invalidateQueries({ queryKey: billingKeys.all });
    },
  });
}

export const useCreatePurchase = () => useCreatePaid<PurchaseBody, Purchase>("entitlements/purchases/");
export const useCreatePromotion = () => useCreatePaid<PromotionBody, Promotion>("promotions/");

import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { isUuid } from "@/lib/organization-filter";
import apiClient from "@/api/client";
import type {
  ApplicationStatus,
  JobFilters,
  JobOfferBody,
  JobOfferCard,
  JobOfferDetail,
  JobOfferFormSettings,
  ManagedJobOffer,
  MyJobApplication,
  OrgJobApplication,
  Paginated,
  Uuid,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { apiErrorCode, httpStatus, shouldRetryQuery } from "@/lib/errors";
import { applicationFormData, type ApplicationDraft } from "@/lib/recruitment";

/**
 * Clés React Query. Offres publiques : survivent au changement de profil. Candidatures et espace d'une organisation
 * (`org`) : privés, `gcTime: 0` pour les listes qui portent des noms de candidats ; jamais de CV en mémoire.
 */
export const jobKeys = {
  all: ["jobs"] as const,
  list: (filters: JobFilters) => ["jobs", "list", filters] as const,
  detail: (id: Uuid) => ["jobs", "detail", id] as const,
  myApplication: (offerId: Uuid) => ["jobs", "my-application", offerId] as const,
  mine: ["jobs", "mine"] as const,
  orgOffers: (orgId: Uuid) => ["jobs", "org", orgId, "offers"] as const,
  offerForm: (orgId: Uuid) => ["jobs", "org", orgId, "offer-form"] as const,
  orgApplications: (orgId: Uuid, offerId: Uuid, status: string) => ["jobs", "org", orgId, "applications", offerId, status] as const,
};

const PUBLIC_STALE_TIME = 60 * 1000;

const cleanParams = (filters: object) => Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== undefined && v !== ""));
const nextPage = <T,>(last: Paginated<T>, pages: Paginated<T>[]) => (last.next ? pages.length + 1 : undefined);
function dedupe<T extends { id: Uuid }>(pages: Paginated<T>[]): T[] {
  const seen = new Set<Uuid>();
  return pages.flatMap((p) => p.results).filter((item) => !seen.has(item.id) && !!seen.add(item.id));
}

// --- Lectures publiques ---

export function useJobOffers(filters: JobFilters) {
  const organization = filters.organization ?? "";
  return useInfiniteQuery({
    queryKey: jobKeys.list(filters),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<JobOfferCard>>("jobs/offers/", { params: { ...cleanParams(filters), ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !organization || isUuid(organization),
    staleTime: PUBLIC_STALE_TIME,
    retry: shouldRetryQuery,
    select: (data) => ({ offers: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

export function useJobOffer(id: Uuid | undefined) {
  return useQuery({
    queryKey: jobKeys.detail(id ?? ""),
    queryFn: async () => (await apiClient.get<JobOfferDetail>(`jobs/offers/${id}/`)).data,
    enabled: !!id,
    staleTime: 30 * 1000,
    retry: shouldRetryQuery,
  });
}

// --- Candidat ---

/** Ma candidature à une offre ; `null` quand je n'ai pas postulé (404 application_not_found). */
export function useMyApplication(offerId: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: jobKeys.myApplication(offerId ?? ""),
    queryFn: async () => {
      try {
        return (await apiClient.get<MyJobApplication>(`jobs/offers/${offerId}/my-application/`)).data;
      } catch (error) {
        if (httpStatus(error) === 404 && apiErrorCode(error) === "application_not_found") return null;
        throw error;
      }
    },
    enabled: !!offerId && isAuthenticated,
    staleTime: 0,
    gcTime: 0,
    retry: shouldRetryQuery,
  });
}

/**
 * Candidature (multipart : CV PDF, message, consentement). Jamais relancée automatiquement, jamais mise en file hors
 * ligne : le CV doit être re-sélectionné après un échec réseau.
 */
export function useApplyToJob(offerId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (draft: ApplicationDraft) => (await apiClient.post<MyJobApplication>(`jobs/offers/${offerId}/apply/`, applicationFormData(draft))).data,
    onSuccess: (application) => {
      queryClient.setQueryData(jobKeys.myApplication(offerId), application);
      void queryClient.invalidateQueries({ queryKey: jobKeys.mine });
    },
    onError: (error) => {
      // Offre fermée ou déjà postulé : la fiche et l'état de ma candidature se relisent
      if (httpStatus(error) === 409) {
        void queryClient.invalidateQueries({ queryKey: jobKeys.detail(offerId) });
        void queryClient.invalidateQueries({ queryKey: jobKeys.myApplication(offerId) });
      }
    },
  });
}

export function useMyApplications() {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: jobKeys.mine,
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<MyJobApplication>>("jobs/applications/mine/", { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    gcTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

/** Retrait d'une candidature : le serveur efface le CV et le message. */
export function useWithdrawApplication() {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (id: Uuid) => (await apiClient.post<MyJobApplication>(`jobs/applications/${id}/withdraw/`)).data,
    onSuccess: (application) => {
      queryClient.setQueryData(jobKeys.myApplication(application.offer.id), application);
      void queryClient.invalidateQueries({ queryKey: jobKeys.mine });
    },
  });
}

// --- Espace organisation ---

export function useOrgJobOffers(orgId: Uuid | undefined, enabled = true) {
  return useInfiniteQuery({
    queryKey: jobKeys.orgOffers(orgId ?? ""),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<ManagedJobOffer>>(`jobs/organizations/${orgId}/offers/`, { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!orgId && enabled,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

/** Réglages du formulaire d'offre : ils doivent être connus avant qu'une offre existe. */
export function useJobOfferForm(orgId: Uuid) {
  return useQuery({
    queryKey: jobKeys.offerForm(orgId),
    queryFn: async () => (await apiClient.get<JobOfferFormSettings>(`jobs/organizations/${orgId}/offer-form/`)).data,
    enabled: !!orgId,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

/** Refus lié aux questions : les réglages ou le gel ont changé depuis l'ouverture du formulaire. */
function refreshAfterScreeningRefusal(queryClient: QueryClient, orgId: Uuid, error: unknown) {
  const code = apiErrorCode(error);
  if (code === "screening_disabled") void queryClient.invalidateQueries({ queryKey: jobKeys.offerForm(orgId) });
  if (code === "screening_questions_locked") void queryClient.invalidateQueries({ queryKey: jobKeys.orgOffers(orgId) });
}

export function useCreateJobOffer(orgId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (body: JobOfferBody) => (await apiClient.post<ManagedJobOffer>(`jobs/organizations/${orgId}/offers/`, body)).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: jobKeys.orgOffers(orgId) });
      void queryClient.invalidateQueries({ queryKey: ["jobs", "list"] });
    },
    onError: (error) => refreshAfterScreeningRefusal(queryClient, orgId, error),
  });
}

/** Modification, fermeture (`status: CLOSED`) ou publication d'une offre. */
export function useUpdateJobOffer(orgId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async ({ id, body }: { id: Uuid; body: JobOfferBody }) =>
      (await apiClient.patch<ManagedJobOffer>(`jobs/organizations/${orgId}/offers/${id}/`, body)).data,
    onSuccess: (offer) => {
      void queryClient.invalidateQueries({ queryKey: jobKeys.orgOffers(orgId) });
      void queryClient.invalidateQueries({ queryKey: ["jobs", "list"] });
      void queryClient.invalidateQueries({ queryKey: jobKeys.detail(offer.id) });
    },
    onError: (error) => refreshAfterScreeningRefusal(queryClient, orgId, error),
  });
}

/** Candidatures non retirées d'une offre : nom du candidat seulement (aucun téléphone ni e-mail). */
export function useOrgApplications(orgId: Uuid | undefined, offerId: Uuid | undefined, status: ApplicationStatus | "", enabled = true) {
  return useInfiniteQuery({
    queryKey: jobKeys.orgApplications(orgId ?? "", offerId ?? "", status),
    queryFn: async ({ pageParam }) =>
      (
        await apiClient.get<Paginated<OrgJobApplication>>(`jobs/organizations/${orgId}/offers/${offerId}/applications/`, {
          params: { ...(status ? { status } : {}), ...(pageParam > 1 ? { page: pageParam } : {}) },
        })
      ).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: !!orgId && !!offerId && enabled,
    staleTime: 0,
    gcTime: 0,
    retry: shouldRetryQuery,
    select: (data) => ({ applications: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

export function useSetApplicationStatus(orgId: Uuid, offerId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async ({ id, status }: { id: Uuid; status: Exclude<ApplicationStatus, "WITHDRAWN"> }) =>
      (await apiClient.patch<OrgJobApplication>(`jobs/applications/${id}/`, { status })).data,
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["jobs", "org", orgId, "applications", offerId] });
    },
  });
}

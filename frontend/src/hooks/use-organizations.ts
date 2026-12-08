import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient, { unwrapList } from "@/api/client";
import type {
  ClosureReasonCode,
  ClosureResponse,
  NameChangeBody,
  NameChangeRequest,
  OrganizationBadges,
  OrganizationInternal,
  OrganizationKycDocument,
  OrganizationLimits,
  OrganizationRestriction,
  OrganizationVerification,
  Paginated,
  Uuid,
  VerificationDecision,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { invalidateContexts } from "@/hooks/use-contexts";
import { shouldRetryQuery } from "@/lib/errors";

// Les routes `accounts/organizations/<id>/…` désignent l'organisation par leur chemin : le profil actif n'y change
// rien (ADR 0006 §6.4). Aucune de ces réponses n'est mise en cache hors ligne (voir lib/cache-rules.ts).

export const organizationKeys = {
  all: ["organizations"] as const,
  limits: () => [...organizationKeys.all, "limits"] as const,
  internal: (id: Uuid) => [...organizationKeys.all, "internal", id] as const,
  verification: (id: Uuid) => [...organizationKeys.all, "verification", id] as const,
  documents: (id: Uuid) => [...organizationKeys.all, "documents", id] as const,
  badges: (id: Uuid) => [...organizationKeys.all, "badges", id] as const,
  history: (id: Uuid) => [...organizationKeys.all, "verification-history", id] as const,
  restrictions: (id: Uuid, history: boolean) => [...organizationKeys.all, "restrictions", id, history ? "history" : "active"] as const,
  nameChanges: (id: Uuid) => [...organizationKeys.all, "name-changes", id] as const,
};

const BASE = "accounts/organizations/";

type Body = FormData | Record<string, unknown>;

/** Limites lues sur le serveur (catégories, longueurs, invitations) : le front n'en code aucune. */
export function useOrganizationLimits() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: organizationKeys.limits(),
    queryFn: async () => (await apiClient.get<OrganizationLimits>(`${BASE}limits/`)).data,
    enabled: isAuthenticated,
    staleTime: 60 * 60 * 1000,
    retry: shouldRetryQuery,
  });
}

/** Détail interne d'une organisation (membre actif). Les refus DENY_* sont lus dans `error` par la page. */
export function useOrganization(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: organizationKeys.internal(id ?? ""),
    queryFn: async () => (await apiClient.get<OrganizationInternal>(`${BASE}${id}/internal/`)).data,
    enabled: isAuthenticated && !!id,
    retry: shouldRetryQuery,
  });
}

/** Après une écriture : détail à jour dans le cache, liste des profils rechargée (nom, logo, rôle). */
function useAfterWrite(beforeRefresh?: (organization: OrganizationInternal) => void) {
  const queryClient = useQueryClient();
  return async (organization: OrganizationInternal) => {
    queryClient.setQueryData(organizationKeys.internal(organization.id), organization);
    beforeRefresh?.(organization);
    await invalidateContexts(queryClient);
  };
}

export function useCreateOrganization() {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (body: Body) => (await apiClient.post<OrganizationInternal>(BASE, body)).data,
    onSuccess: afterWrite,
  });
}

export function useUpdateOrganization(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (body: Body) => (await apiClient.patch<OrganizationInternal>(`${BASE}${id}/`, body)).data,
    onSuccess: afterWrite,
  });
}

/** Corps de `POST closure/` (contrat L1-17 §3.1). Le mot de passe n'est jamais conservé : `gcTime: 0`, aucune relance. */
export interface RequestClosureBody {
  reason_code: ClosureReasonCode;
  password: string;
}

/**
 * Demander la fermeture de l'organisation (administrateur principal, `org.archive`). Remplace `archive/`. Action sensible : jamais
 * mise en pause hors ligne puis rejouée, aucune relance automatique, la mutation (et le mot de passe) quitte le cache aussitôt.
 * `beforeRefresh` : appelé avant le rechargement des profils (retour silencieux au profil personnel).
 */
export function useRequestClosure(id: Uuid, beforeRefresh?: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (action sensible)
    gcTime: 0,
    retry: false,
    mutationFn: async ({ reason_code, password }: RequestClosureBody) =>
      (await apiClient.post<ClosureResponse>(`${BASE}${id}/closure/`, { confirm: true, password, reason_code })).data,
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: organizationKeys.internal(id) });
      beforeRefresh?.();
      await invalidateContexts(queryClient);
    },
  });
}

/** Annuler une fermeture en cours (`DELETE closure/`, sans mot de passe). L'organisation repasse dans `results` après relecture des profils. */
export function useCancelClosure(id: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    gcTime: 0,
    retry: false,
    mutationFn: async () => (await apiClient.delete<ClosureResponse>(`${BASE}${id}/closure/`)).data,
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: organizationKeys.internal(id) });
      await invalidateContexts(queryClient);
    },
  });
}

/** Confirmer l'activité d'une organisation inactive (`POST resume/`, capacité `org.confirm_activity`). Renvoie `OrganizationInternal`. */
export function useResumeOrganization(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    networkMode: "always",
    gcTime: 0,
    retry: false,
    mutationFn: async () => (await apiClient.post<OrganizationInternal>(`${BASE}${id}/resume/`, { confirm: true })).data,
    onSuccess: afterWrite,
  });
}

/**
 * Restrictions d'une organisation (`org.view_restrictions`, contrat §2.1) : effectives par défaut ; `history` ajoute les levées et
 * expirées, chargé à la demande seulement. `enabled` faux pour les rôles sans la capacité : aucune requête n'est alors envoyée.
 */
export function useOrganizationRestrictions(id: Uuid | undefined, { history = false, enabled = true }: { history?: boolean; enabled?: boolean } = {}) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: organizationKeys.restrictions(id ?? "", history),
    queryFn: async ({ pageParam }) =>
      (
        await apiClient.get<Paginated<OrganizationRestriction>>(`${BASE}${id}/restrictions/`, {
          params: { ...(history ? { history: "true" } : {}), ...(pageParam > 1 ? { page: pageParam } : {}) },
        })
      ).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: isAuthenticated && !!id && enabled,
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
    retry: shouldRetryQuery,
  });
}

/** Sortie volontaire (204). Retire l'organisation du cache et recharge les profils. */
export function useLeaveOrganization(id: Uuid, beforeRefresh?: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await apiClient.post(`${BASE}${id}/leave/`);
    },
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: organizationKeys.internal(id) });
      queryClient.removeQueries({ queryKey: organizationKeys.verification(id) });
      queryClient.removeQueries({ queryKey: organizationKeys.documents(id) });
      beforeRefresh?.();
      await invalidateContexts(queryClient);
    },
  });
}

// --- Vérification (pièces) ---

export function useOrganizationVerification(id: Uuid | undefined) {
  return useQuery({
    queryKey: organizationKeys.verification(id ?? ""),
    queryFn: async () => (await apiClient.get<OrganizationVerification>(`${BASE}${id}/verification/`)).data,
    enabled: !!id,
    retry: shouldRetryQuery,
  });
}

/**
 * Pièces déposées (métadonnées seulement : le serveur ne renvoie jamais le fichier).
 * Réservé par le serveur à `org.verification_submit` (L1-01-B6) : passer `enabled: false`
 * pour les autres rôles, sinon la requête finit en 403 `DENY_PERMISSION`.
 */
export function useOrganizationDocuments(id: Uuid | undefined, { enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: organizationKeys.documents(id ?? ""),
    queryFn: async () => unwrapList<OrganizationKycDocument>((await apiClient.get<Paginated<OrganizationKycDocument>>(`${BASE}${id}/kyc/documents/`)).data),
    enabled: !!id && enabled,
    retry: shouldRetryQuery,
  });
}

/** Badges précis publics d'une organisation (L1-02) : aucun numéro, aucune pièce, aucun score. */
export function useOrganizationBadges(id: Uuid | undefined) {
  return useQuery({
    queryKey: organizationKeys.badges(id ?? ""),
    queryFn: async () => (await apiClient.get<OrganizationBadges>(`${BASE}${id}/badges/`)).data,
    enabled: !!id,
    retry: shouldRetryQuery,
  });
}

/** Historique des décisions de vérification (réservé à `org.verification_submit`), du plus récent au plus ancien. */
export function useVerificationHistory(id: Uuid | undefined, { enabled = true }: { enabled?: boolean } = {}) {
  return useInfiniteQuery({
    queryKey: organizationKeys.history(id ?? ""),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<VerificationDecision>>(`${BASE}${id}/verification/history/`, { params: pageParam > 1 ? { page: pageParam } : undefined })).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: !!id && enabled,
    retry: shouldRetryQuery,
    select: (data) => data.pages.flatMap((page) => page.results),
  });
}

function useInvalidateVerification(id: Uuid) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: organizationKeys.verification(id) }),
      queryClient.invalidateQueries({ queryKey: organizationKeys.documents(id) }),
      queryClient.invalidateQueries({ queryKey: organizationKeys.internal(id) }),
    ]);
}

/** Dépôt d'une pièce (multipart `document_type` + `file`). Jamais mis en file hors ligne. */
export function useUploadOrganizationDocument(id: Uuid) {
  const invalidate = useInvalidateVerification(id);
  return useMutation({
    mutationFn: async ({ type, file }: { type: string; file: File }) => {
      const data = new FormData();
      data.append("document_type", type);
      data.append("file", file);
      return (await apiClient.post<OrganizationKycDocument>(`${BASE}${id}/kyc/documents/`, data)).data;
    },
    onSuccess: invalidate,
  });
}

/** Suppression d'une pièce en attente ou refusée (409 si validée). */
export function useDeleteOrganizationDocument(id: Uuid) {
  const invalidate = useInvalidateVerification(id);
  return useMutation({
    mutationFn: async (documentId: Uuid) => {
      await apiClient.delete(`${BASE}${id}/kyc/documents/${documentId}/`);
    },
    onSuccess: invalidate,
  });
}

// --- Demande de modification du nom (L1-17-B5, contrat §4) ---

/** Taille de page de la liste : la demande ouverte est la plus récente, elle figure toujours en première page. */
const NAME_CHANGE_PAGE_SIZE = 5;

/**
 * Demandes de modification du nom (`org.request_name_change`, plus récentes d'abord). `enabled` faux pour les autres rôles : aucune
 * requête. Les noms proposés ne quittent jamais le réseau seul : la route est privée (voir lib/cache-rules.ts).
 */
export function useNameChangeRequests(id: Uuid | undefined, { enabled = true }: { enabled?: boolean } = {}) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: organizationKeys.nameChanges(id ?? ""),
    queryFn: async () => unwrapList<NameChangeRequest>((await apiClient.get<Paginated<NameChangeRequest>>(`${BASE}${id}/name-change-requests/`, { params: { page_size: NAME_CHANGE_PAGE_SIZE } })).data),
    enabled: isAuthenticated && !!id && enabled,
    retry: shouldRetryQuery,
  });
}

/** Après une écriture : liste des demandes et détail interne (`name_change.open_request_id`) relus. */
function useInvalidateNameChanges(id: Uuid) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: organizationKeys.nameChanges(id) }),
      queryClient.invalidateQueries({ queryKey: organizationKeys.internal(id) }),
    ]);
}

/**
 * Envoyer une demande (`POST name-change-requests/`, mot de passe exigé). Action sensible : jamais mise en pause hors ligne puis
 * rejouée, aucune relance, le mot de passe quitte le cache aussitôt (`gcTime: 0`). Même en cas d'échec « déjà ouverte » ou « non
 * requise », la liste et le détail sont relus par l'appelant.
 */
export function useCreateNameChangeRequest(id: Uuid) {
  const invalidate = useInvalidateNameChanges(id);
  return useMutation({
    networkMode: "always",
    gcTime: 0,
    retry: false,
    mutationFn: async (body: NameChangeBody) => (await apiClient.post<NameChangeRequest>(`${BASE}${id}/name-change-requests/`, body)).data,
    onSuccess: invalidate,
  });
}

/** Annuler une demande ouverte (`POST …/<rid>/cancel/`, sans mot de passe). */
export function useCancelNameChangeRequest(id: Uuid) {
  const invalidate = useInvalidateNameChanges(id);
  return useMutation({
    networkMode: "always",
    gcTime: 0,
    retry: false,
    mutationFn: async (requestId: Uuid) => (await apiClient.post<NameChangeRequest>(`${BASE}${id}/name-change-requests/${requestId}/cancel/`)).data,
    onSuccess: invalidate,
  });
}

/**
 * Justificatif rattaché à une demande (`POST kyc/documents/` avec `name_change_request_id`). Une pièce rattachée ne donne aucun badge
 * avant la décision (règle 3). Jamais mis en file hors ligne : le fichier est à ré-sélectionner après un échec réseau.
 */
export function useUploadNameChangeDocument(id: Uuid) {
  const invalidateRequests = useInvalidateNameChanges(id);
  const invalidateVerification = useInvalidateVerification(id);
  return useMutation({
    networkMode: "always",
    gcTime: 0,
    retry: false,
    mutationFn: async ({ requestId, type, file }: { requestId: Uuid; type: string; file: File }) => {
      const data = new FormData();
      data.append("document_type", type);
      data.append("name_change_request_id", requestId);
      data.append("file", file);
      return (await apiClient.post<OrganizationKycDocument>(`${BASE}${id}/kyc/documents/`, data)).data;
    },
    onSuccess: () => Promise.all([invalidateRequests(), invalidateVerification()]),
  });
}

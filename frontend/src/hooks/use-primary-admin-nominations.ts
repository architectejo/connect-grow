import { useEffect, useRef } from "react";
import { onlineManager, useInfiniteQuery, useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { CreateNominationBody, Paginated, PrimaryAdminNomination, Uuid } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { invalidateContexts } from "@/hooks/use-contexts";
import { teamKeys } from "@/hooks/use-organization-team";
import { organizationKeys } from "@/hooks/use-organizations";
import { getApiErrorCode, isNetworkError } from "@/lib/api-errors";
import { shouldRetryQuery } from "@/lib/errors";
import { isOpenNomination } from "@/lib/nominations";

// Nominations d'un Administrateur principal (contrat L1-01 §7.3, spec D2 §4.6, §6, §10). Réponses `private, no-store`
// avec des noms abrégés : mémoire de l'onglet seulement (service worker en réseau seul, lib/cache-rules.ts). Le mot de
// passe de ressaisie ne passe que par le corps du POST de création : jamais dans une URL, une clé, un stockage ni un journal.

const base = (orgId: Uuid) => `accounts/organizations/${orgId}/primary-admin-nominations/`;
export const nominationsUrl = base;
export const nominationActionUrl = (orgId: Uuid, nominationId: Uuid, action: "accept" | "decline" | "cancel") =>
  `${base(orgId)}${nominationId}/${action}/`;

/**
 * Nominations ouvertes (`?status=open`, 20 par page, « Voir plus »). Tous les rôles : le serveur ne renvoie aux rôles autres
 * qu'Administrateur principal et administrateur que celles qui les visent. Filtrées côté client sur les statuts ouverts
 * (l'interface ne calcule jamais l'échéance elle-même : une nomination échue arrive `EXPIRED` et n'est pas rendue).
 */
export function useNominations(orgId: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: teamKeys.nominations(orgId ?? ""),
    queryFn: async ({ pageParam }) =>
      (
        await apiClient.get<Paginated<PrimaryAdminNomination>>(nominationsUrl(orgId as Uuid), {
          params: { status: "open", ...(pageParam > 1 ? { page: pageParam } : {}) },
        })
      ).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: isAuthenticated && !!orgId,
    staleTime: 0,
    refetchOnWindowFocus: false,
    retry: shouldRetryQuery,
    select: (data) => {
      const seen = new Set<Uuid>();
      const nominations = data.pages
        .flatMap((page) => page.results)
        .filter((n) => isOpenNomination(n) && !seen.has(n.nomination_id) && !!seen.add(n.nomination_id));
      return { nominations };
    },
  });
}

const refreshNominations = (queryClient: QueryClient, orgId: Uuid) => {
  // Rechargement en arrière-plan, jamais renvoyé : la mutation (et la fenêtre) n'attend pas la liste
  void queryClient.invalidateQueries({ queryKey: teamKeys.nominations(orgId) });
};

/** Mon rôle a changé, ou a peut-être changé (nomination acceptée) : tout ce qui en dépend se réaligne. */
function refreshAfterRoleChange(queryClient: QueryClient, orgId: Uuid) {
  refreshNominations(queryClient, orgId);
  void queryClient.invalidateQueries({ queryKey: teamKeys.members(orgId) });
  void queryClient.invalidateQueries({ queryKey: teamKeys.awaiting(orgId) });
  void queryClient.invalidateQueries({ queryKey: organizationKeys.internal(orgId) });
  void invalidateContexts(queryClient);
}

/** Après un refus : l'écran se réaligne sur la réalité (nominations, membres, rôle de l'acteur). */
function refreshAfterNominationRefusal(queryClient: QueryClient, orgId: Uuid, error: unknown) {
  const code = getApiErrorCode(error);
  if (code === "nomination_not_found" || code === "nomination_not_pending") {
    // La nomination a pu être approuvée entre-temps : mon rôle, les profils et les membres sont peut-être différents
    refreshAfterRoleChange(queryClient, orgId);
  } else if (code === "nomination_already_open") {
    refreshNominations(queryClient, orgId);
  } else if (code === "member_not_found" || code === "invalid_nomination" || code === "last_owner" || code === "last_effective_owner") {
    refreshNominations(queryClient, orgId);
    void queryClient.invalidateQueries({ queryKey: teamKeys.members(orgId) });
  } else if (code === "DENY_PERMISSION" || code === "DENY_RELATION" || code === "DENY_OBJECT_STATE" || code === "DENY_SECURITY") {
    refreshNominations(queryClient, orgId);
    void queryClient.invalidateQueries({ queryKey: teamKeys.members(orgId) });
    void queryClient.invalidateQueries({ queryKey: organizationKeys.internal(orgId) });
  }
}

/**
 * Après une coupure réseau sans réponse, l'action a peut-être abouti : `refresh` (par défaut les nominations) est lancé au retour du réseau
 * (un seul abonnement à `onlineManager`, désabonné ensuite) ou, au plus tard, au démontage du dialogue. Jamais de relance
 * de la mutation elle-même.
 */
function useRefreshOnReconnect(orgId: Uuid, refresh: (queryClient: QueryClient, orgId: Uuid) => void = refreshNominations) {
  const queryClient = useQueryClient();
  const pending = useRef<(() => void) | null>(null);
  const settle = () => {
    const unsubscribe = pending.current;
    if (!unsubscribe) return;
    pending.current = null;
    unsubscribe();
    refresh(queryClient, orgId);
  };
  const settleRef = useRef(settle);
  settleRef.current = settle;
  useEffect(() => () => settleRef.current(), []);
  return () => {
    if (pending.current) return;
    pending.current = onlineManager.subscribe((isOnline) => {
      if (isOnline) settleRef.current();
    });
  };
}

/**
 * Proposer un membre comme Administrateur principal (`201`, aucun rôle ne change). `gcTime: 0` : la mutation et le mot de
 * passe qu'elle porte quittent le cache dès le démontage du dialogue. Aucune relance automatique, aucune file hors ligne.
 */
export function useCreateNomination(orgId: Uuid) {
  const queryClient = useQueryClient();
  const watchReconnect = useRefreshOnReconnect(orgId);
  return useMutation({
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (action sensible)
    mutationFn: async (body: CreateNominationBody) => (await apiClient.post<PrimaryAdminNomination>(nominationsUrl(orgId), body)).data,
    gcTime: 0,
    retry: false,
    onSuccess: () => refreshNominations(queryClient, orgId),
    onError: (error) => {
      if (isNetworkError(error)) watchReconnect();
      else refreshAfterNominationRefusal(queryClient, orgId, error);
    },
  });
}

/**
 * Accepter une nomination qui me vise (`{confirm: true}`, sans mot de passe). `COMPLETED` : mon rôle a changé, les nominations,
 * les membres, les demandes à confirmer, l'organisation (`my_role`, capacités) et les profils sont rechargés ; de même après
 * une coupure réseau sans réponse (l'issue est inconnue). `PENDING_REVIEW` : aucun rôle ne change, seules les nominations le sont.
 */
export function useAcceptNomination(orgId: Uuid) {
  const queryClient = useQueryClient();
  const watchReconnect = useRefreshOnReconnect(orgId, refreshAfterRoleChange);
  return useMutation({
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (action sensible)
    mutationFn: async (nominationId: Uuid) =>
      (await apiClient.post<PrimaryAdminNomination>(nominationActionUrl(orgId, nominationId, "accept"), { confirm: true })).data,
    gcTime: 0,
    retry: false,
    onSuccess: (data) => {
      if (data.status === "COMPLETED") refreshAfterRoleChange(queryClient, orgId);
      else refreshNominations(queryClient, orgId);
    },
    onError: (error) => {
      if (isNetworkError(error)) watchReconnect();
      else refreshAfterNominationRefusal(queryClient, orgId, error);
    },
  });
}

/**
 * Refuser une nomination qui me vise (`PENDING_ACCEPTANCE`) ou **retirer mon acceptation** pendant la revue
 * (`PENDING_REVIEW`) : même route `decline/` (contrat §7.3.3), `204`, la nomination passe à `DECLINED`. Mon rôle ne change pas.
 */
export function useDeclineNomination(orgId: Uuid) {
  const queryClient = useQueryClient();
  const watchReconnect = useRefreshOnReconnect(orgId);
  return useMutation({
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (action sensible)
    mutationFn: async (nominationId: Uuid) => {
      await apiClient.post(nominationActionUrl(orgId, nominationId, "decline"));
    },
    gcTime: 0,
    retry: false,
    onSuccess: () => refreshNominations(queryClient, orgId),
    onError: (error) => {
      if (isNetworkError(error)) watchReconnect();
      else refreshAfterNominationRefusal(queryClient, orgId, error);
    },
  });
}

/** Annuler une nomination ouverte (initiateur ou Administrateur principal effectif ; `204`, aucun rôle ne change). */
export function useCancelNomination(orgId: Uuid) {
  const queryClient = useQueryClient();
  const watchReconnect = useRefreshOnReconnect(orgId);
  return useMutation({
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (action sensible)
    mutationFn: async (nominationId: Uuid) => {
      await apiClient.post(nominationActionUrl(orgId, nominationId, "cancel"));
    },
    gcTime: 0,
    retry: false,
    onSuccess: () => refreshNominations(queryClient, orgId),
    onError: (error) => {
      if (isNetworkError(error)) watchReconnect();
      else refreshAfterNominationRefusal(queryClient, orgId, error);
    },
  });
}

import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";
import apiClient from "@/api/client";
import type { LegalAcceptanceBody, LegalDocumentVersion, LegalKind, LegalVersionHistory, LegalVersions, MyLegalStatus } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { httpStatus } from "@/lib/errors";
import { parseApiErrors } from "@/lib/validation-core";

export const LEGAL_KINDS: readonly LegalKind[] = ["cgu", "confidentialite"];

/** Chemin public de chaque document. */
export const LEGAL_PATHS: Record<LegalKind, string> = { cgu: "/cgu", confidentialite: "/confidentialite" };

/** Clé i18n du titre de chaque document. */
export const LEGAL_TITLE_KEYS: Record<LegalKind, string> = { cgu: "legal.cgu.title", confidentialite: "legal.confidentialite.title" };

export const legalKeys = {
  all: ["legal"] as const,
  versions: ["legal", "versions"] as const,
  document: (kind: LegalKind, version?: string) => ["legal", "document", kind, version ?? null] as const,
  history: (kind: LegalKind) => ["legal", "history", kind] as const,
  mine: ["legal", "mine"] as const,
  accept: ["legal", "accept"] as const,
};

/** Lien vers une version précise d'un document, ou vers la version en vigueur sans `version`. */
export function legalVersionPath(kind: LegalKind, version?: string): string {
  return version ? `${LEGAL_PATHS[kind]}?version=${encodeURIComponent(version)}` : LEGAL_PATHS[kind];
}

/** Versions en vigueur des CGU et de la politique de confidentialité, envoyées à l'inscription. */
export function useLegalVersions() {
  return useQuery({
    queryKey: legalKeys.versions,
    queryFn: async () => (await apiClient.get<LegalVersions>("accounts/legal/")).data,
    staleTime: 5 * 60 * 1000,
  });
}

/** Texte d'un document : version en vigueur, ou version demandée (404 si elle est inconnue). */
export function useLegalDocument(kind: LegalKind, version?: string) {
  return useQuery({
    queryKey: legalKeys.document(kind, version),
    queryFn: async () => {
      const url = `accounts/legal/${kind}/`;
      const response = version ? await apiClient.get<LegalDocumentVersion>(url, { params: { version } }) : await apiClient.get<LegalDocumentVersion>(url);
      return response.data;
    },
    staleTime: 5 * 60 * 1000,
  });
}

/** Versions publiées d'un document, de la plus récente à la plus ancienne. */
export function useLegalHistory(kind: LegalKind) {
  return useQuery({
    queryKey: legalKeys.history(kind),
    queryFn: async () => (await apiClient.get<LegalVersionHistory>(`accounts/legal/${kind}/versions/`)).data,
    staleTime: 5 * 60 * 1000,
  });
}

/**
 * Documents acceptés par l'utilisateur connecté.
 * Le bandeau commun lit cet état sur toutes les pages : il reste frais 15 minutes, et `retryOnMount: false`
 * évite de relancer une lecture en échec à chaque changement de page.
 */
export function useMyLegal({ retryOnMount = true }: { retryOnMount?: boolean } = {}) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: legalKeys.mine,
    queryFn: async () => (await apiClient.get<MyLegalStatus>("accounts/me/legal/")).data,
    enabled: isAuthenticated,
    staleTime: 15 * 60 * 1000,
    retryOnMount,
  });
}

/**
 * Écrans sans bandeau de réacceptation : les documents eux-mêmes (lecture), et l'onglet « Sécurité » des
 * paramètres, dont la section « Documents acceptés » porte déjà la même demande.
 */
export function hidesLegalNotice(pathname: string, search: string): boolean {
  const path = pathname.replace(/\/+$/, "");
  if (LEGAL_KINDS.some((kind) => LEGAL_PATHS[kind] === path)) return true;
  return path === "/settings" && new URLSearchParams(search).get("tab") === "security";
}

/**
 * État à présenter dans le bandeau commun, ou null : visiteur, chargement, lecture en échec, acceptation à jour,
 * ou écran exclu (`hidesLegalNotice`).
 */
export function useLegalNotice(): MyLegalStatus | null {
  const { isAuthenticated } = useAuth();
  const { pathname, search } = useLocation();
  const { data } = useMyLegal({ retryOnMount: false });
  if (!isAuthenticated || data?.up_to_date !== false || hidesLegalNotice(pathname, search)) return null;
  return data;
}

/** Refus parce qu'une des versions envoyées n'est plus en vigueur (400 par champ). */
export function isOutdatedLegalVersion(error: unknown): boolean {
  if (httpStatus(error) !== 400) return false;
  const { fields } = parseApiErrors(error);
  return !!(fields.accepted_terms_version || fields.accepted_privacy_version);
}

/**
 * Enregistre l'acceptation des versions en vigueur. Un seul envoi à la fois dans toute l'application, même si
 * l'utilisateur change de page pendant l'envoi : `accept` renvoie alors false sans rien envoyer.
 * Sur un refus de version, l'état et les textes sont rechargés avant que l'erreur ne remonte.
 */
export function useAcceptLegal() {
  const queryClient = useQueryClient();
  const isSending = useIsMutating({ mutationKey: legalKeys.accept }) > 0;
  const { mutateAsync } = useMutation({
    mutationKey: legalKeys.accept,
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (accord donné par l'utilisateur)
    mutationFn: async (versions: LegalVersions) => {
      const body: LegalAcceptanceBody = { accepted_terms_version: versions.cgu, accepted_privacy_version: versions.confidentialite };
      return (await apiClient.post<MyLegalStatus>("accounts/me/legal/", body)).data;
    },
    // Une lecture en cours ne doit pas réécrire l'ancien état par-dessus la réponse
    onMutate: () => queryClient.cancelQueries({ queryKey: legalKeys.mine }),
    // Cache vidé entre-temps (déconnexion) : rien n'est réécrit pour le compte suivant
    onSuccess: (status) => {
      queryClient.setQueryData<MyLegalStatus>(legalKeys.mine, (previous) => previous && status);
    },
    onError: async (error) => {
      if (isOutdatedLegalVersion(error)) await queryClient.invalidateQueries({ queryKey: legalKeys.all });
    },
  });

  const accept = async (versions: LegalVersions): Promise<boolean> => {
    if (queryClient.isMutating({ mutationKey: legalKeys.accept }) > 0) return false;
    await mutateAsync(versions);
    return true;
  };

  return { accept, isSending };
}

/** Sépare le titre `# …` en tête du Markdown (affiché en h1 par la page) du reste du corps. */
export function splitLegalTitle(body: string): { title: string | null; rest: string } {
  const match = /^\s*#\s+([^\n]+)\n?/.exec(body);
  if (!match) return { title: null, rest: body };
  return { title: match[1].trim(), rest: body.slice(match[0].length) };
}

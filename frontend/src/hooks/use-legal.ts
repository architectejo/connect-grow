import { useIsMutating, useMutation, useQuery, useQueryClient, type Query } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";
import apiClient from "@/api/client";
import type { LegalAcceptanceBody, LegalDocumentVersion, LegalKind, LegalVersionHistory, LegalVersions, MyLegalStatus } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { httpStatus } from "@/lib/errors";
import { tokenAccount, tokenStorage } from "@/lib/tokens";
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

/** Durée pendant laquelle l'état du compte est repris tel quel, et délai avant de relire après un échec. */
const MY_LEGAL_INTERVAL_MS = 15 * 60 * 1000;

/**
 * Documents acceptés par l'utilisateur connecté.
 * `spaced` (bandeau commun, présent sur toutes les pages) : après un échec, un changement de page ne relance la
 * lecture qu'au bout de 15 minutes ; elle reprend aussi au retour du réseau.
 */
export function useMyLegal({ spaced = false }: { spaced?: boolean } = {}) {
  const { isAuthenticated } = useAuth();
  const previous = useQueryClient().getQueryState(legalKeys.mine);
  const waiting = spaced && previous?.status === "error" && Date.now() - previous.errorUpdatedAt < MY_LEGAL_INTERVAL_MS;
  return useQuery({
    queryKey: legalKeys.mine,
    queryFn: async () => (await apiClient.get<MyLegalStatus>("accounts/me/legal/")).data,
    enabled: isAuthenticated,
    staleTime: MY_LEGAL_INTERVAL_MS,
    retryOnMount: !waiting,
    refetchOnMount: !waiting,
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
 * ou écran exclu (`hidesLegalNotice`). Seul `up_to_date` fait foi : après un retour à une version antérieure déjà
 * acceptée, `acceptances` et `current` peuvent différer alors que le compte est à jour.
 */
export function useLegalNotice(): MyLegalStatus | null {
  const { isAuthenticated } = useAuth();
  const { pathname, search } = useLocation();
  const { data } = useMyLegal({ spaced: true });
  if (!isAuthenticated || data?.up_to_date !== false || hidesLegalNotice(pathname, search)) return null;
  return data;
}

/** Refus parce qu'une des versions envoyées n'est plus en vigueur (400 par champ). */
export function isOutdatedLegalVersion(error: unknown): boolean {
  if (httpStatus(error) !== 400) return false;
  const { fields } = parseApiErrors(error);
  return !!(fields.accepted_terms_version || fields.accepted_privacy_version);
}

interface AcceptingSession {
  query: Query | undefined;
  account: string | null;
}

/**
 * Enregistre l'acceptation des versions données. Un seul envoi à la fois dans toute l'application, même si
 * l'utilisateur change de page pendant l'envoi. `accept` renvoie false si rien n'est à confirmer à l'écran : envoi
 * déjà en cours, ou session fermée entre-temps.
 * Sur un refus de version, l'état et les textes sont rechargés avant que l'erreur ne remonte.
 */
export function useAcceptLegal() {
  const queryClient = useQueryClient();
  const isSending = useIsMutating({ mutationKey: legalKeys.accept }) > 0;
  // Session qui donne son accord : une réponse tardive n'est jamais écrite dans l'état du compte connecté ensuite sur le
  // même appareil. Deux repères, car aucun ne suffit seul : la requête `mine` en cache (la déconnexion la supprime, mais une
  // connexion par-dessus une autre session la conserve en la vidant) et le compte du jeton (inchangé quand il est renouvelé).
  const currentSession = (): AcceptingSession => ({
    query: queryClient.getQueryCache().find({ queryKey: legalKeys.mine }),
    account: tokenAccount(tokenStorage.getAccess()),
  });
  const isStillOpen = (session: AcceptingSession) => {
    const { query, account } = currentSession();
    return query === session.query && account === session.account;
  };
  const { mutateAsync } = useMutation({
    mutationKey: legalKeys.accept,
    networkMode: "always", // jamais en pause puis exécutée au retour du réseau (accord donné par l'utilisateur)
    mutationFn: async ({ versions }: { versions: LegalVersions; session: AcceptingSession }) => {
      const body: LegalAcceptanceBody = { accepted_terms_version: versions.cgu, accepted_privacy_version: versions.confidentialite };
      return (await apiClient.post<MyLegalStatus>("accounts/me/legal/", body)).data;
    },
    onSuccess: async (status, { session }) => {
      if (!isStillOpen(session)) return;
      // Une lecture partie avant l'accord ne doit pas remettre l'ancien état
      await queryClient.cancelQueries({ queryKey: legalKeys.mine });
      queryClient.setQueryData<MyLegalStatus>(legalKeys.mine, status);
    },
    onError: async (error, { session }) => {
      if (isOutdatedLegalVersion(error) && isStillOpen(session)) await queryClient.invalidateQueries({ queryKey: legalKeys.all });
    },
  });

  const accept = async (versions: LegalVersions): Promise<boolean> => {
    const session = currentSession();
    if (!session.query || queryClient.isMutating({ mutationKey: legalKeys.accept }) > 0) return false;
    try {
      await mutateAsync({ versions, session });
    } catch (error) {
      if (!isStillOpen(session)) return false;
      throw error;
    }
    return isStillOpen(session);
  };

  return { accept, isSending };
}

/** Sépare le titre `# …` en tête du Markdown (affiché en h1 par la page) du reste du corps. */
export function splitLegalTitle(body: string): { title: string | null; rest: string } {
  const match = /^\s*#\s+([^\n]+)\n?/.exec(body);
  if (!match) return { title: null, rest: body };
  return { title: match[1].trim(), rest: body.slice(match[0].length) };
}

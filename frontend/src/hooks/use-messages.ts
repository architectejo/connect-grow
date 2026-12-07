import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import apiClient, { unwrapList } from "@/api/client";
import type { ContextType, Uuid } from "@/api/types";
import { httpStatus, isRateLimited, retryAfterSeconds, shouldRetryQuery } from "@/lib/errors";
import { useRealtimeStatus } from "@/lib/realtime";

/** Profil vendeur d'une conversation (ADR 0006 §9.8). Le nom affiché est celui de `other_participant`. */
export interface ConversationSellerContext {
  type: ContextType;
  id: Uuid;
}

export interface ConversationItem {
  id: Uuid;
  /** Côté acheteur d'une conversation d'organisation : l'organisation (nom, jamais un membre) ; côté équipe : l'acheteur, nom abrégé. */
  other_participant?: { id?: Uuid; photo?: string | null; full_name?: string } | null;
  post_title?: string | null;
  /** null : conversation personnelle ou ancienne conversation sans profil vendeur. */
  seller_context?: ConversationSellerContext | null;
  /** Messages de l'autre côté non lus (boîte d'équipe : état commun à l'équipe). */
  unread_count?: number;
  /** `sender_id` : l'organisation quand le message vient de son équipe, jamais un membre. */
  last_message?: { content: string; created_at: string | Date; is_read?: boolean; sender_id?: Uuid } | null;
}

export interface MessageItem {
  id: Uuid;
  conversation?: Uuid;
  /** Identifiant de l'organisation quand le message vient de son équipe, sinon celui du compte (null si supprimé). */
  sender: Uuid | null;
  /** Nom affiché de l'expéditeur : le nom de l'organisation quand le message vient de son côté, jamais celui du membre (ADR 0006 §9.8) ; « Utilisateur supprimé » sans auteur. */
  sender_name?: string;
  sender_context?: { type: ContextType; id: Uuid } | null;
  content: string;
  is_read?: boolean;
  created_at: string;
  /** Fourni par le serveur : le message est « de mon côté » (moi, ou mon organisation). */
  is_me: boolean;
}

export const messageKeys = {
  all: ["messages"] as const,
  conversations: ["messages", "conversations"] as const,
  thread: (conversationId: Uuid) => ["messages", "thread", conversationId] as const,
};

export const MESSAGES_POLL_MS = 5_000;
export const CONVERSATIONS_POLL_MS = 15_000;
/** Filet de sécurité quand le temps réel est connecté (événement perdu, tâche cron d'un autre processus). */
export const REALTIME_SAFETY_POLL_MS = 60_000;
const DEFAULT_PAUSE_MS = 30_000;

/**
 * Délai avant la prochaine actualisation de la conversation (false = arrêt).
 * - 401, 403, 404 : la conversation n'est plus accessible, on arrête d'interroger.
 * - 429 : pause pendant Retry-After (30 s par défaut), puis reprise.
 * Le reste du temps : toutes les 5 s (60 s si le temps réel est connecté). React Query suspend déjà les requêtes onglet masqué
 * (`refetchIntervalInBackground: false`).
 */
export function messagesRefetchInterval(error: unknown, realtime = false): number | false {
  const status = httpStatus(error);
  if (status === 401 || status === 403 || status === 404) return false;
  if (isRateLimited(error)) return Math.max(MESSAGES_POLL_MS, (retryAfterSeconds(error) ?? DEFAULT_PAUSE_MS / 1000) * 1000);
  return realtime ? REALTIME_SAFETY_POLL_MS : MESSAGES_POLL_MS;
}

/**
 * Conversations de l'utilisateur. L'API renvoie un tableau tant qu'on n'envoie ni `?page` ni `?page_size`
 * (OptionalPagination) et ce front n'en envoie jamais ; unwrapList reste tolérant à l'enveloppe paginée.
 */
export function useConversations(enabled = true) {
  const realtime = useRealtimeStatus("messaging") === "connected";
  return useQuery({
    queryKey: messageKeys.conversations,
    queryFn: async () => unwrapList<ConversationItem>((await apiClient.get("interactions/conversations/")).data),
    enabled,
    retry: shouldRetryQuery,
    // Repli HTTP : la liste et ses compteurs restent à jour sans WebSocket (arrêt si l'accès est refusé)
    refetchInterval: (q) => {
      const next = messagesRefetchInterval(q.state.error, realtime);
      return next === false ? false : Math.max(next, CONVERSATIONS_POLL_MS);
    },
    refetchIntervalInBackground: false,
  });
}

/** Messages d'une conversation, actualisés périodiquement (même règle de pagination que les conversations). */
export function useConversationMessages(conversationId?: Uuid) {
  const realtime = useRealtimeStatus("messaging") === "connected";
  const query = useQuery({
    queryKey: messageKeys.thread(conversationId ?? ""),
    queryFn: async () =>
      unwrapList<MessageItem>((await apiClient.get("interactions/messages/", { params: { conversation: conversationId } })).data),
    enabled: !!conversationId,
    retry: shouldRetryQuery,
    refetchInterval: (q) => messagesRefetchInterval(q.state.error, realtime),
    refetchIntervalInBackground: false,
  });
  return { ...query, isPaused: isRateLimited(query.error) };
}

/** Marque la conversation lue. Un échec est sans gravité : le compteur reste et la prochaine ouverture réessaie. */
export function useMarkConversationRead() {
  const queryClient = useQueryClient();
  return useCallback(
    async (conversationId: Uuid) => {
      try {
        await apiClient.post(`interactions/conversations/${conversationId}/read/`);
      } catch {
        return;
      }
      queryClient.setQueryData<ConversationItem[]>(messageKeys.conversations, (previous) =>
        previous?.map((c) => (c.id === conversationId ? { ...c, unread_count: 0 } : c)),
      );
    },
    [queryClient],
  );
}

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type {
  HelpArticleDetail,
  HelpArticleSummary,
  HelpCategory,
  Paginated,
  SupportConfig,
  SupportMessage,
  SupportTicket,
  SupportTicketInput,
  SupportTicketSummary,
  Uuid,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { shouldRetryQuery } from "@/lib/errors";

// Aide et support (L1-21). Les demandes sont `private, no-store` : pas de cache persistant.
export const supportKeys = {
  all: ["support"] as const,
  config: () => [...supportKeys.all, "config"] as const,
  categories: () => [...supportKeys.all, "categories"] as const,
  articles: (f: HelpFilters) => [...supportKeys.all, "articles", f] as const,
  article: (slug: string) => [...supportKeys.all, "article", slug] as const,
  mine: () => [...supportKeys.all, "mine"] as const,
  ticket: (id: Uuid) => [...supportKeys.all, "ticket", id] as const,
  guest: (id: Uuid) => [...supportKeys.all, "guest", id] as const,
};

export interface HelpFilters {
  category?: string;
  q?: string;
  faq?: boolean;
}

const TOKEN_HEADER = "X-Support-Token";

export function useSupportConfig() {
  return useQuery({
    queryKey: supportKeys.config(),
    queryFn: async () => (await apiClient.get<SupportConfig>("support/config/")).data,
    staleTime: 5 * 60 * 1000,
  });
}

export function useHelpCategories() {
  return useQuery({
    queryKey: supportKeys.categories(),
    queryFn: async () => (await apiClient.get<HelpCategory[] | Paginated<HelpCategory>>("support/help/categories/")).data,
    select: (data) => (Array.isArray(data) ? data : data.results),
    staleTime: 5 * 60 * 1000,
  });
}

export function useHelpArticles(filters: HelpFilters) {
  return useInfiniteQuery({
    queryKey: supportKeys.articles(filters),
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const params: Record<string, string | number> = { page: pageParam };
      if (filters.category) params.category = filters.category;
      if (filters.q) params.q = filters.q;
      if (filters.faq) params.faq = 1;
      return (await apiClient.get<Paginated<HelpArticleSummary>>("support/help/articles/", { params })).data;
    },
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
  });
}

export function useHelpArticle(slug: string | undefined) {
  return useQuery({
    queryKey: supportKeys.article(slug ?? ""),
    queryFn: async () => (await apiClient.get<HelpArticleDetail>(`support/help/articles/${slug}/`)).data,
    enabled: !!slug,
  });
}

export function useMyTickets() {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: supportKeys.mine(),
    initialPageParam: 1,
    enabled: isAuthenticated,
    staleTime: 0,
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<SupportTicketSummary>>("support/tickets/mine/", { params: { page: pageParam } })).data,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
  });
}

export function useTicket(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: supportKeys.ticket(id ?? ""),
    queryFn: async () => (await apiClient.get<SupportTicket>(`support/tickets/${id}/`)).data,
    enabled: isAuthenticated && !!id,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

export function useGuestTicket(id: Uuid | undefined, token: string | null) {
  return useQuery({
    queryKey: supportKeys.guest(id ?? ""),
    queryFn: async () =>
      (await apiClient.get<SupportTicket>(`support/tickets/guest/${id}/`, { headers: { [TOKEN_HEADER]: token } })).data,
    enabled: !!id && !!token,
    staleTime: 0,
    retry: false,
  });
}

export function useCreateTicket() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: SupportTicketInput) => (await apiClient.post<SupportTicket>("support/tickets/", input)).data,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: supportKeys.mine() }),
  });
}

/** Réponse d'un membre (`token` absent) ou d'un visiteur (`token` = code de suivi). */
export function useReplyTicket(id: Uuid, token?: string | null) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: string) => {
      const url = token ? `support/tickets/guest/${id}/messages/` : `support/tickets/${id}/messages/`;
      return (await apiClient.post<SupportMessage>(url, { body }, token ? { headers: { [TOKEN_HEADER]: token } } : undefined)).data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: token ? supportKeys.guest(id) : supportKeys.ticket(id) });
      void queryClient.invalidateQueries({ queryKey: supportKeys.mine() });
    },
  });
}

export function useCloseTicket(id: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => (await apiClient.post(`support/tickets/${id}/close/`)).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: supportKeys.ticket(id) });
      void queryClient.invalidateQueries({ queryKey: supportKeys.mine() });
    },
  });
}

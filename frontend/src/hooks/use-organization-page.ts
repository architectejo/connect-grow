import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import apiClient from "@/api/client";
import type { OrganizationPageData, OrganizationPost, Paginated, Review, Uuid } from "@/api/types";
import i18n from "@/i18n";
import { describeApiError } from "@/lib/api-errors";
import { shouldRetryQuery } from "@/lib/errors";

// Page publique d'une organisation et fil de publications (DEMO-A, contrat §1 et §3).

export const orgPageKeys = {
  all: ["org-page"] as const,
  page: (id: Uuid) => [...orgPageKeys.all, "page", id] as const,
  posts: (id: Uuid) => [...orgPageKeys.all, "posts", id] as const,
  reviews: (id: Uuid) => [...orgPageKeys.all, "reviews", id] as const,
};

export const orgPageUrl = (id: Uuid) => `pages/organizations/${id}/`;
export const orgPostsUrl = (id: Uuid) => `${orgPageUrl(id)}posts/`;

/** Page publique. 404 : introuvable (réponse neutre), jamais relancé automatiquement. */
export function useOrganizationPage(id: Uuid | undefined) {
  return useQuery({
    queryKey: orgPageKeys.page(id ?? ""),
    queryFn: async () => (await apiClient.get<OrganizationPageData>(orgPageUrl(id as Uuid))).data,
    enabled: !!id,
    retry: shouldRetryQuery,
  });
}

/** Dédoublonne par identifiant (une ligne peut changer de page entre deux chargements). */
export function flattenPages<T>(pages: Paginated<T>[], idOf: (row: T) => string): { items: T[]; count: number } {
  const seen = new Set<string>();
  const items = pages.flatMap((p) => p.results).filter((row) => !seen.has(idOf(row)) && !!seen.add(idOf(row)));
  return { items, count: pages[0]?.count ?? items.length };
}

/** Fil de publications, du plus récent au plus ancien, 20 par page. */
export function useOrganizationPosts(id: Uuid | undefined, enabled = true) {
  return useInfiniteQuery({
    queryKey: orgPageKeys.posts(id ?? ""),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<OrganizationPost>>(orgPostsUrl(id as Uuid), { params: pageParam > 1 ? { page: pageParam } : undefined })).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: !!id && enabled,
    retry: shouldRetryQuery,
    select: (data) => flattenPages(data.pages, (p) => p.id),
  });
}

/** Avis du vendeur (note par contexte seulement, règle 4). À n'appeler qu'après un 200 de la page (dette §3). */
export function useSellerReviews(id: Uuid | undefined, enabled = true) {
  return useInfiniteQuery({
    queryKey: orgPageKeys.reviews(id ?? ""),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<Review>>("interactions/reviews/", { params: { seller: id, page: pageParam } })).data,
    initialPageParam: 1,
    getNextPageParam: (last, pages) => (last.next ? pages.length + 1 : undefined),
    enabled: !!id && enabled,
    retry: shouldRetryQuery,
    select: (data) => flattenPages(data.pages, (r) => r.id),
  });
}

export interface PostInput {
  body: string;
  image?: File | null;
}

/** Corps de la publication : multipart seulement quand il y a une image (sinon JSON). */
export function buildPostPayload({ body, image }: PostInput): FormData | { body: string } {
  const text = body.trim();
  if (!image) return { body: text };
  const form = new FormData();
  form.append("body", text);
  form.append("image", image);
  return form;
}

export function fieldErrorMessage(error: unknown, field: "body" | "image"): string | undefined {
  const response = (error as { response?: { status?: number; data?: Record<string, unknown> } } | null)?.response;
  if (response?.status !== 400) return undefined;
  const value = response.data?.[field];
  const first = Array.isArray(value) ? value[0] : value;
  return typeof first === "string" ? first : undefined;
}

/** Erreur 400 portant sur un champ (`{"body": [...]}` / `{"image": [...]}`), et non un refus d'action. */
export function isFieldError(error: unknown): boolean {
  return fieldErrorMessage(error, "body") !== undefined || fieldErrorMessage(error, "image") !== undefined;
}

/**
 * Publier un message. Aucune mise en pause hors ligne ni relance : un envoi n'est jamais rejoué plus tard
 * (`networkMode: "always"`). Rien n'est affiché comme publié avant la réponse 201 du serveur.
 */
export function usePublishPost(orgId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (input: PostInput) => (await apiClient.post<OrganizationPost>(orgPostsUrl(orgId), buildPostPayload(input))).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: orgPageKeys.posts(orgId) });
      void queryClient.invalidateQueries({ queryKey: orgPageKeys.page(orgId) });
      toast.success(i18n.t("orgPage.posts.published"));
    },
    onError: (error) => {
      // Le champ fautif (400) est affiché dans le formulaire ; les autres refus par une alerte
      if (!isFieldError(error)) toast.error(describeApiError(error, { inOrganization: true }));
    },
  });
}

export function useDeletePost(orgId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (postId: Uuid) => {
      await apiClient.delete(`${orgPostsUrl(orgId)}${postId}/`);
    },
    onSuccess: () => {
      toast.success(i18n.t("orgPage.posts.deleted"));
    },
    onError: (error) => toast.error(describeApiError(error, { inOrganization: true })),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: orgPageKeys.posts(orgId) });
      void queryClient.invalidateQueries({ queryKey: orgPageKeys.page(orgId) });
    },
  });
}

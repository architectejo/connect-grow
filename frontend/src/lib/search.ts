import type { Paginated, Post, PostFilters, PostOrdering, PostSort } from "@/api/types";
import { unwrapList } from "@/api/client";
import i18n from "@/i18n";

/** Taille d'une page de résultats (réseau mobile : les images ne sont chargées qu'au fil du défilement). */
export const SEARCH_PAGE_SIZE = 12;

export const DEFAULT_SORT: PostSort = "relevance";

export const POST_SORTS: { value: PostSort; labelKey: string }[] = [
  { value: "relevance", labelKey: "marketplace.sort.relevance" },
  { value: "recent", labelKey: "marketplace.sort.recent" },
  { value: "price_asc", labelKey: "marketplace.sort.priceAsc" },
  { value: "price_desc", labelKey: "marketplace.sort.priceDesc" },
  { value: "rating", labelKey: "marketplace.sort.rating" },
];

/** Tri proposé seulement avec « Près de moi » : le serveur le prend aussi par défaut quand `near` est présent. */
export const DISTANCE_SORT = { value: "distance" as PostSort, labelKey: "marketplace.sort.distance" };

/** Anciens liens partagés : `ordering=` devient `sort=`. */
export const LEGACY_ORDERINGS: Record<PostOrdering, PostSort> = {
  "-visibility_score": "relevance",
  "-created_at": "recent",
  price: "price_asc",
  "-price": "price_desc",
};

/** Paramètres envoyés à `GET marketplace/posts/` (DEMO-B §4). */
export function searchRequestParams(filters: PostFilters, page: number): Record<string, string | number> {
  const hasPrice = !!(filters.price_min || filters.price_max);
  const all: Record<string, string | number | undefined> = {
    ...filters,
    // Aucun prix n'est converti : une fourchette porte toujours sur une devise (USD par défaut)
    currency: filters.currency || (hasPrice ? "USD" : undefined),
    near: filters.near || filters.commune,
    sort: filters.sort === DEFAULT_SORT ? undefined : filters.sort,
    ordering: undefined,
    page,
    page_size: SEARCH_PAGE_SIZE,
  };
  return Object.fromEntries(Object.entries(all).filter(([, value]) => value !== undefined && value !== "")) as Record<string, string | number>;
}

/** Réponse de la recherche ramenée à l'enveloppe paginée (une réponse en cache peut encore être un tableau). */
export function toSearchPage(data: unknown): Paginated<Post> {
  const results = unwrapList<Post>(data);
  if (Array.isArray(data)) return { count: results.length, next: null, previous: null, results };
  const page = (data ?? {}) as Partial<Paginated<Post>>;
  return { count: page.count ?? results.length, next: page.next ?? null, previous: page.previous ?? null, results };
}

/** Message d'un filtre refusé par le serveur (400 `{detail, code, field}`) ; `null` pour toute autre erreur. */
export function searchErrorMessage(error: unknown): string | null {
  const response = (error as { response?: { status?: number; data?: { code?: unknown; detail?: unknown } } } | null)?.response;
  if (response?.status !== 400) return null;
  const { code, detail } = response.data ?? {};
  if (typeof code === "string" && i18n.exists(`marketplace.searchError.${code}`)) return i18n.t(`marketplace.searchError.${code}`);
  return typeof detail === "string" && detail ? detail : i18n.t("marketplace.searchError.fallback");
}

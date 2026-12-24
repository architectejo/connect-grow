import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient, { unwrapList } from "@/api/client";
import type { CampaignCard, Category, City, EventCard, HomeBlockName, HomeResponse, JobOfferCard, Paginated, Post } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { apiErrorMessage, httpStatus, shouldRetryQuery } from "@/lib/errors";
import { campaignKeys } from "@/hooks/use-campaigns";
import { useEvents } from "@/hooks/use-events";
import { jobKeys } from "@/hooks/use-jobs";
import { marketplaceKeys, usePosts } from "@/hooks/use-marketplace";

/**
 * Accueil agrégé (PERF-1b) : un seul appel `GET home/` remplace six requêtes. Les anciens hooks restent le repli :
 * erreur réseau, 404, 5xx -> tous les blocs retombent sur leur ancien appel ; bloc en erreur -> ce bloc seulement ;
 * 429 et 400 -> jamais de repli (message, pas de boucle).
 */
export const homeKeys = { root: (authenticated: boolean) => ["home", authenticated] as const };

const HOME_STALE_TIME = 60 * 1000;
const REFERENCE_STALE_TIME = 60 * 60 * 1000;
export const HOME_POSTS_COUNT = 8;
const RECOMMENDED = { ordering: "-visibility_score" } as const;
const UPCOMING = { when: "upcoming" } as const;
const NO_FILTER = {};

export const HOME_BLOCKS: HomeBlockName[] = ["categories", "cities", "posts", "events", "campaigns", "jobs"];

/** Panne de transport ou d'indisponibilité : le repli sur les anciens appels est autorisé (jamais pour 400 ni 429). */
export function isFallbackError(error: unknown): boolean {
  const status = httpStatus(error);
  return status === undefined || status === 404 || status >= 500;
}

export function useHome() {
  const { isAuthenticated } = useAuth();
  const queryClient = useQueryClient();
  return useQuery({
    queryKey: homeKeys.root(isAuthenticated),
    queryFn: async () => {
      // Un visiteur connecté garde l'appel personnalisé des offres (favoris, proximité) : `home/` n'est jamais personnalisé.
      const blocks = isAuthenticated ? HOME_BLOCKS.filter((name) => name !== "posts") : HOME_BLOCKS;
      const { data } = await apiClient.get<HomeResponse>("home/", { params: { blocks: blocks.join(",") } });
      // Seuls les référentiels complets alimentent les clés partagées : les listes d'accueil sont tronquées (3 éléments)
      // et fausseraient les pages paginées. Les offres personnalisées ne passent jamais ici.
      if (data.blocks.categories?.status === "ok") queryClient.setQueryData(marketplaceKeys.categories(), data.blocks.categories.results);
      if (data.blocks.cities?.status === "ok") queryClient.setQueryData(marketplaceKeys.cities(), data.blocks.cities.results);
      return data;
    },
    staleTime: HOME_STALE_TIME,
    retry: false,
  });
}

export interface HomeBlockState<T> {
  items: T[];
  isLoading: boolean;
  isError: boolean;
  /** Message d'attente (429) ou d'erreur de requête (400) ; undefined : texte générique de l'état d'erreur. */
  errorMessage?: string;
  refetch: () => void;
  isRefetching: boolean;
}

interface BlockTypes {
  categories: Category;
  cities: City;
  posts: Post;
  events: EventCard;
  campaigns: CampaignCard;
  jobs: JobOfferCard;
}

/** Données d'un bloc de l'accueil : depuis `home/`, ou depuis l'ancien hook en repli (jamais les deux). */
export function useHomeBlock<K extends HomeBlockName>(name: K): HomeBlockState<BlockTypes[K]> {
  const { isAuthenticated } = useAuth();
  const home = useHome();
  // Offres d'un visiteur connecté : toujours l'appel personnalisé, lancé en parallèle de `home/` et indépendant de lui.
  const personalPosts = name === "posts" && isAuthenticated;
  const homeFailed = home.isError;
  const fallbackAll = homeFailed && isFallbackError(home.error);
  // 429 ou 400 de `home/` : message, sans repli. Jamais pour les offres personnelles, que `home/` ne charge pas (anomalie A1).
  const blocked = homeFailed && !fallbackAll && !personalPosts;
  const block = home.data?.blocks[name];
  const fallback = !blocked && (fallbackAll || block?.status === "error");

  // Les six repli sont déclarés à chaque rendu (règle des hooks) mais ne partent que si `enabled`. Nouvelle tentative :
  // celle des anciens hooks (`shouldRetryQuery`, explicite dans `useCampaigns` et `useJobOffers`, valeur par défaut
  // du QueryClient de l'application pour `useCategories`, `useCities` et `usePosts`).
  const categories = useQuery({
    queryKey: marketplaceKeys.categories(),
    queryFn: async () => unwrapList<Category>((await apiClient.get("marketplace/categories/")).data),
    staleTime: REFERENCE_STALE_TIME,
    enabled: name === "categories" && fallback,
  });
  const cities = useQuery({
    queryKey: marketplaceKeys.cities(),
    queryFn: async () => unwrapList<City>((await apiClient.get("marketplace/cities/")).data),
    staleTime: REFERENCE_STALE_TIME,
    enabled: name === "cities" && fallback,
  });
  const posts = usePosts(personalPosts ? { ...RECOMMENDED, page_size: HOME_POSTS_COUNT } : RECOMMENDED, HOME_POSTS_COUNT, {
    enabled: name === "posts" && (personalPosts || fallback),
  });
  const events = useEvents(UPCOMING, name === "events" && fallback);
  const campaigns = useInfiniteQuery({
    queryKey: campaignKeys.list("active", ""),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<CampaignCard>>("campaigns/", { params: { status: "active", ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: (last: Paginated<CampaignCard>, pages: Paginated<CampaignCard>[]) => (last.next ? pages.length + 1 : undefined),
    staleTime: 30 * 1000,
    retry: shouldRetryQuery,
    enabled: name === "campaigns" && fallback,
    select: (data) => data.pages.flatMap((page) => page.results),
  });
  const jobs = useInfiniteQuery({
    queryKey: jobKeys.list(NO_FILTER),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<JobOfferCard>>("jobs/offers/", { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: (last: Paginated<JobOfferCard>, pages: Paginated<JobOfferCard>[]) => (last.next ? pages.length + 1 : undefined),
    staleTime: 60 * 1000,
    retry: shouldRetryQuery,
    enabled: name === "jobs" && fallback,
    select: (data) => data.pages.flatMap((page) => page.results),
  });

  // Chaque ancien hook renvoie sa propre forme : on la ramène à une liste.
  const legacy = {
    categories: { q: categories, items: categories.data },
    cities: { q: cities, items: cities.data },
    posts: { q: posts, items: posts.data },
    events: { q: events, items: events.data?.events },
    campaigns: { q: campaigns, items: campaigns.data },
    jobs: { q: jobs, items: jobs.data },
  }[name];

  const useLegacy = fallback || personalPosts;
  let state: HomeBlockState<unknown>;
  if (blocked) {
    state = { items: [], isLoading: false, isError: true, errorMessage: apiErrorMessage(home.error), refetch: () => void home.refetch(), isRefetching: home.isFetching };
  } else if (useLegacy) {
    state = {
      items: legacy.items ?? [],
      isLoading: legacy.q.isLoading,
      isError: legacy.q.isError,
      refetch: () => void legacy.q.refetch(),
      isRefetching: legacy.q.isRefetching,
    };
  } else {
    state = {
      items: block?.results ?? [],
      isLoading: home.isPending,
      isError: false,
      refetch: () => void home.refetch(),
      isRefetching: home.isRefetching,
    };
  }
  return state as HomeBlockState<BlockTypes[K]>;
}

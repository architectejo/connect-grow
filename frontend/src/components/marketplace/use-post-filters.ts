import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import type { PostFilters, PostOrdering } from "@/api/types";
import { useFeatures } from "@/hooks/use-features";
import { DEFAULT_SORT, LEGACY_ORDERINGS } from "@/lib/search";

export const FILTER_KEYS = [
  "search",
  "category",
  "city",
  "commune",
  "currency",
  "condition",
  "is_exchangeable",
  "price_min",
  "price_max",
  "seller_type",
  "org_type",
  "quote_only",
  "min_rating",
  "sort",
  "seller",
] as const satisfies readonly (keyof PostFilters)[];

export type FilterKey = (typeof FILTER_KEYS)[number];
export type FilterPatch = Partial<Record<FilterKey, string | undefined>>;
export type SetFilters = (patch: FilterPatch, options?: { replace?: boolean }) => void;

/** Filtres qui réduisent les résultats (le tri et la recherche texte sont affichés à part). */
export const REFINING_KEYS = [
  "category",
  "city",
  "commune",
  "currency",
  "condition",
  "is_exchangeable",
  "price_min",
  "price_max",
  "seller_type",
  "org_type",
  "quote_only",
  "min_rating",
] as const satisfies readonly FilterKey[];

/**
 * Filtres de la marketplace lus et écrits dans l'URL (partageables). Un choix explicite ajoute une entrée
 * d'historique (le retour arrière le défait) ; la saisie au clavier remplace l'entrée courante (`replace`).
 */
export function usePostFilters() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { exchangeEnabled } = useFeatures();

  const filters = useMemo(() => {
    const result: Record<string, string> = {};
    for (const key of FILTER_KEYS) {
      const value = searchParams.get(key);
      // Troc éteint : le paramètre de l'URL est ignoré (jamais envoyé au serveur, jamais compté).
      if (key === "is_exchangeable" && !exchangeEnabled) continue;
      if (value) result[key] = key === "seller_type" ? value.toUpperCase() : value;
    }
    const legacy = LEGACY_ORDERINGS[searchParams.get("ordering") as PostOrdering];
    if (!result.sort && legacy && legacy !== DEFAULT_SORT) result.sort = legacy;
    return result as PostFilters;
  }, [searchParams, exchangeEnabled]);

  const setFilters: SetFilters = useCallback(
    (patch, options) => {
      const next = new URLSearchParams(searchParams);
      if ("sort" in patch) next.delete("ordering");
      for (const [key, value] of Object.entries(patch)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      if (next.get("sort") === DEFAULT_SORT) next.delete("sort");
      if (next.toString() !== searchParams.toString()) setSearchParams(next, { replace: options?.replace ?? false });
    },
    [searchParams, setSearchParams],
  );

  const resetFilters = useCallback(() => {
    const next = new URLSearchParams();
    if (filters.sort) next.set("sort", filters.sort);
    setSearchParams(next);
  }, [filters.sort, setSearchParams]);

  const activeCount = REFINING_KEYS.filter((key) => !!filters[key]).length;

  return { filters, setFilters, resetFilters, activeCount };
}

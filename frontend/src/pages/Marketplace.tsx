import { useEffect, useMemo, useState } from "react";
import { Link, Navigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useInView } from "react-intersection-observer";
import { ArrowUpDown, MapPinOff, Plus, Search, SearchX, SlidersHorizontal, X } from "lucide-react";
import type { SellerContextType } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetFooter, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { AppShell } from "@/components/layout/AppShell";
import { EmptyState, ErrorState, PageHeader, PostCard, PostGrid, PostGridSkeleton } from "@/components/common";
import { SponsoredResults } from "@/components/billing/SponsoredResults";
import { ActiveFilters } from "@/components/marketplace/ActiveFilters";
import { FiltersPanel } from "@/components/marketplace/FiltersPanel";
import { usePostFilters } from "@/components/marketplace/use-post-filters";
import { useDebouncedCallback } from "@/hooks/use-debounced-callback";
import { NearMeControl } from "@/components/geo/NearMeControl";
import { useNearMe } from "@/hooks/use-near-me";
import { geoErrorKind } from "@/lib/geo";
import { useCategories, usePostSearch, useToggleFavorite } from "@/hooks/use-marketplace";
import { isRateLimited, rateLimitMessage } from "@/lib/errors";
import { sellerPath } from "@/lib/post";
import { DEFAULT_SORT, DISTANCE_SORT, POST_SORTS, SEARCH_PAGE_SIZE, searchErrorMessage } from "@/lib/search";
import { cn } from "@/lib/utils";

const SEARCH_DEBOUNCE = 400;

const Marketplace = () => {
  const { t } = useTranslation();
  const { filters: urlFilters, setFilters, resetFilters, activeCount } = usePostFilters();
  const nearMe = useNearMe();
  // « Près de moi » : coordonnées gardées en mémoire (jamais dans l'URL). Sans position, le tri « distance » n'a pas de sens.
  const filters = useMemo(
    () => ({
      ...urlFilters,
      ...(nearMe.near ? { near: nearMe.near, radius_km: nearMe.radiusKm } : {}),
      ...(!nearMe.near && urlFilters.sort === "distance" ? { sort: undefined } : {}),
    }),
    [urlFilters, nearMe.near, nearMe.radiusKm],
  );
  const { data: categories = [] } = useCategories();
  const { data, isLoading, isError, error, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage, isFetchNextPageError } =
    usePostSearch(filters);
  const posts = data?.pages.flatMap((page) => page.results) ?? [];
  const total = data?.pages[0]?.count ?? 0;
  const toggleFavorite = useToggleFavorite();

  const [searchInput, setSearchInput] = useState(filters.search ?? "");
  const [sheetOpen, setSheetOpen] = useState(false);
  // Défilement infini : la sentinelle est remontée après chaque page, donc un seul chargement par apparition
  const { ref: sentinelRef } = useInView({
    rootMargin: "400px",
    onChange: (inView) => {
      if (inView && !isFetching && !isFetchNextPageError) void fetchNextPage();
    },
  });

  // La saisie est appliquée après une courte pause ; elle remplace l'entrée d'historique courante
  const { run: searchLater, cancel } = useDebouncedCallback(
    (value: string) => setFilters({ search: value.trim() || undefined }, { replace: true }),
    SEARCH_DEBOUNCE,
  );

  // Retour arrière ou réinitialisation : le champ suit l'URL (sans retirer une espace en cours de frappe)
  useEffect(() => {
    cancel();
    setSearchInput((current) => (current.trim() === (filters.search ?? "") ? current : (filters.search ?? "")));
  }, [filters.search, cancel]);

  const reset = () => {
    cancel();
    setSearchInput("");
    resetFilters();
  };

  // Ancien lien « boutique » : la vitrine d'un vendeur a désormais sa propre page
  if (filters.seller) {
    const type = (filters.seller_type ?? "USER").toUpperCase() as SellerContextType;
    return <Navigate to={sellerPath(["USER", "PROVIDER", "ORGANIZATION"].includes(type) ? type : "USER", filters.seller)} replace />;
  }

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    cancel();
    setFilters({ search: searchInput.trim() || undefined });
  };

  const selectedCategory = categories.find((c) => c.id === filters.category);
  const title = filters.search
    ? t("marketplace.resultsFor", { query: filters.search })
    : selectedCategory
      ? selectedCategory.name
      : t("marketplace.allPosts");
  const hasRefinements = activeCount > 0 || !!filters.search;
  const sort = filters.sort || (nearMe.near ? DISTANCE_SORT.value : DEFAULT_SORT);
  const sortOptions = nearMe.near ? [DISTANCE_SORT, ...POST_SORTS.filter((option) => option.value !== DEFAULT_SORT)] : POST_SORTS;
  const geoError = isError ? geoErrorKind(error) : null;
  const invalidFilters = isError && !geoError ? searchErrorMessage(error) : null;
  const priceSortWithoutCurrency =
    (sort === "price_asc" || sort === "price_desc") && !filters.currency && !filters.price_min && !filters.price_max;

  return (
    <AppShell>
      <PageHeader
        eyebrow={t("marketplace.eyebrow")}
        title={title}
        description={isLoading ? t("marketplace.searching") : t(filters.city ? "marketplace.count" : "marketplace.inCity", { count: total })}
        className="mb-5"
      />

      {/* Recherche, filtres (mobile) et tri */}
      <div className="flex flex-col gap-2 sm:flex-row">
        <form onSubmit={handleSearch} role="search" className="relative flex-1">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-5 w-5 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <input
            value={searchInput}
            onChange={(e) => {
              setSearchInput(e.target.value);
              searchLater(e.target.value);
            }}
            placeholder={t("marketplace.searchPlaceholder")}
            aria-label={t("marketplace.searchLabel")}
            enterKeyHint="search"
            className="h-12 w-full rounded-xl border bg-card pl-11 pr-24 text-base shadow-soft outline-none transition-shadow placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring"
          />
          {searchInput && (
            <button
              type="button"
              onClick={() => {
                cancel();
                setSearchInput("");
                setFilters({ search: undefined });
              }}
              className="absolute right-[4.75rem] top-1/2 -translate-y-1/2 rounded-full p-1.5 text-muted-foreground hover:bg-secondary"
              aria-label={t("marketplace.clearSearch")}
            >
              <X className="h-4 w-4" />
            </button>
          )}
          <Button type="submit" size="sm" className="absolute right-1.5 top-1/2 -translate-y-1/2">
            {t("marketplace.searchOk")}
          </Button>
        </form>

        <div className="flex gap-2">
          <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
            <SheetTrigger asChild>
              <Button variant="outline" className="h-12 flex-1 rounded-xl bg-card lg:hidden">
                <SlidersHorizontal aria-hidden />
                {t("marketplace.filters")}
                {activeCount > 0 && (
                  <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-primary px-1.5 text-[11px] text-primary-foreground">
                    {activeCount}
                  </span>
                )}
              </Button>
            </SheetTrigger>
            <SheetContent side="bottom" className="flex max-h-[88vh] flex-col rounded-t-3xl p-0">
              <SheetHeader className="border-b px-5 py-4 text-left">
                <SheetTitle>{t("marketplace.filters")}</SheetTitle>
              </SheetHeader>
              <div className="flex-1 overflow-y-auto px-5 py-5">
                <FiltersPanel filters={filters} onChange={setFilters} />
              </div>
              <SheetFooter className="flex-row gap-2 border-t p-4 pb-safe">
                <Button variant="ghost" onClick={reset} disabled={activeCount === 0}>
                  {t("common.reset")}
                </Button>
                <Button className="flex-1" onClick={() => setSheetOpen(false)}>
                  {isFetching ? t("marketplace.searchingShort") : t("marketplace.seeResults", { count: total })}
                </Button>
              </SheetFooter>
            </SheetContent>
          </Sheet>

          <Select
            value={sort}
            onValueChange={(value) => setFilters({ sort: value })}
          >
            <SelectTrigger className="h-12 flex-1 gap-2 rounded-xl bg-card shadow-soft sm:w-52 sm:flex-none" aria-label={t("marketplace.sortLabel")}>
              <ArrowUpDown className="h-4 w-4 shrink-0 text-primary" aria-hidden />
              <span className="min-w-0 flex-1 truncate text-left">
                <SelectValue />
              </span>
            </SelectTrigger>
            <SelectContent className="rounded-xl">
              {sortOptions.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {t(option.labelKey)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="mt-3">
        <NearMeControl nearMe={nearMe} idPrefix="market-near" />
      </div>

      {/* Catégories en accès rapide */}
      {categories.length > 0 && (
        <div className="-mx-4 mt-4 flex gap-2 overflow-x-auto px-4 pb-1 scrollbar-none md:mx-0 md:flex-wrap md:px-0">
          {[{ id: "", name: t("marketplace.allCategories") }, ...categories].map((category) => {
            const selected = (filters.category ?? "") === category.id;
            return (
              <button
                key={category.id || "all"}
                type="button"
                aria-pressed={selected}
                onClick={() => setFilters({ category: category.id ? category.id : undefined })}
                className={cn(
                  "shrink-0 rounded-full border px-4 py-2 text-sm font-semibold transition-colors",
                  selected
                    ? "border-foreground bg-foreground text-background"
                    : "bg-card text-muted-foreground hover:border-foreground/30 hover:text-foreground",
                )}
              >
                {category.name}
              </button>
            );
          })}
        </div>
      )}

      <div className="mt-6 grid gap-8 lg:grid-cols-[260px_1fr]">
        <aside className="hidden lg:block" aria-label={t("marketplace.filters")}>
          <div className="sticky top-24 space-y-5">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold">{t("marketplace.refine")}</h2>
              {activeCount > 0 && (
                <button type="button" onClick={reset} className="text-sm font-semibold text-primary hover:underline">
                  {t("common.reset")}
                </button>
              )}
            </div>
            <FiltersPanel filters={filters} onChange={setFilters} />
          </div>
        </aside>

        <section aria-live="polite" aria-busy={isFetching} className="min-w-0 space-y-4">
          <ActiveFilters filters={filters} onChange={setFilters} onReset={reset} />

          {priceSortWithoutCurrency && <p className="text-sm text-muted-foreground">{t("marketplace.priceSortNote")}</p>}
          {sort === "rating" && <p className="text-sm text-muted-foreground">{t("marketplace.ratingSortNote")}</p>}

          {isLoading ? (
            <PostGridSkeleton count={SEARCH_PAGE_SIZE} className="lg:grid-cols-3" />
          ) : invalidFilters ? (
            <div role="alert">
              <EmptyState
                icon={SearchX}
                title={t("marketplace.invalidTitle")}
                description={invalidFilters}
                action={
                  <Button variant="outline" onClick={reset}>
                    {t("common.reset")}
                  </Button>
                }
              />
            </div>
          ) : geoError ? (
            <div role="alert">
              <EmptyState
                icon={MapPinOff}
                title={t(geoError === "consent_required" ? "geo.listError.consentTitle" : "marketplace.invalidTitle")}
                description={t(`geo.listError.${geoError === "consent_required" ? "consentText" : geoError === "near_required" ? "nearRequired" : geoError === "invalid_radius" ? "invalidRadius" : "invalidCoordinates"}`)}
                action={
                  geoError === "consent_required" ? (
                    <Button onClick={nearMe.openConsent}>{t("geo.listError.consentAction")}</Button>
                  ) : (
                    <Button variant="outline" onClick={() => { nearMe.clear(); setFilters({ sort: undefined }); }}>
                      {t("common.reset")}
                    </Button>
                  )
                }
              />
            </div>
          ) : isError && posts.length === 0 ? (
            <ErrorState
              description={isRateLimited(error) ? rateLimitMessage(error) : undefined}
              onRetry={() => void refetch()}
              isRetrying={isFetching}
            />
          ) : posts.length === 0 ? (
            <EmptyState
              icon={SearchX}
              title={t("marketplace.emptyTitle")}
              description={nearMe.near ? `${t("geo.empty")} ${t("geo.onlyLocated")}` : hasRefinements ? t("marketplace.emptyFiltered") : t("marketplace.emptyNone")}
              action={
                hasRefinements ? (
                  <Button variant="outline" onClick={reset}>
                    {t("marketplace.widenSearch")}
                  </Button>
                ) : (
                  <Button asChild>
                    <Link to="/create-post">
                      <Plus aria-hidden /> {t("common.publishPost")}
                    </Link>
                  </Button>
                )
              }
            />
          ) : (
            <>
              <PostGrid className={cn("lg:grid-cols-3 transition-opacity", isFetching && !isFetchingNextPage && "opacity-60")}>
                {/* Emplacements « Sponsorisé » intercalés : l'ordre organique reste celui du serveur */}
                <SponsoredResults
                  items={posts}
                  excludeIds={[]}
                  city={filters.city}
                  commune={filters.commune}
                  category={filters.category}
                  complete={!hasNextPage}
                >
                  {(post) => <PostCard post={post} isFavorite={post.is_favorited} onToggleFavorite={toggleFavorite} />}
                </SponsoredResults>
              </PostGrid>
              {isFetchingNextPage && <PostGridSkeleton count={3} className="lg:grid-cols-3" />}
              {hasNextPage && !isFetchingNextPage && (
                <div ref={sentinelRef} className="flex flex-col items-center gap-2 py-4">
                  {isFetchNextPageError && (
                    <p role="alert" className="text-sm text-destructive">
                      {t("marketplace.loadMoreFailed")}
                    </p>
                  )}
                  <Button variant="outline" onClick={() => void fetchNextPage()}>
                    {isFetchNextPageError ? t("states.retry") : t("marketplace.loadMore")}
                  </Button>
                </div>
              )}
              {!hasNextPage && total > SEARCH_PAGE_SIZE && (
                <p className="py-6 text-center text-sm text-muted-foreground">{t("marketplace.seenAll", { count: total })}</p>
              )}
            </>
          )}
        </section>
      </div>
    </AppShell>
  );
};

export default Marketplace;

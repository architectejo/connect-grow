import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LifeBuoy, Search } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useHelpArticles, useHelpCategories } from "@/hooks/use-support";

/** Centre d'aide public : catégories, recherche, FAQ et articles. */
const Help = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const [params, setParams] = useSearchParams();
  const category = params.get("category") ?? undefined;
  const q = params.get("q") ?? undefined;
  const [text, setText] = useState(q ?? "");
  const categories = useHelpCategories();
  const articles = useHelpArticles({ category, q });
  const faq = useHelpArticles({ faq: true });
  const searching = !!(category || q);
  const items = articles.data?.pages.flatMap((p) => p.results) ?? [];

  const update = (next: { category?: string; q?: string }) => {
    const p = new URLSearchParams();
    if (next.category) p.set("category", next.category);
    if (next.q) p.set("q", next.q);
    setParams(p);
  };

  return (
    <AppShell>
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-extrabold md:text-3xl">{t("help.title")}</h1>
        <p className="text-sm text-muted-foreground">{t("help.description")}</p>
      </header>

      <form
        role="search"
        className="mb-6 flex flex-col gap-2 sm:flex-row sm:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          update({ category, q: text.trim() || undefined });
        }}
      >
        <div className="flex-1 space-y-1.5">
          <Label htmlFor="help-search">{t("help.searchLabel")}</Label>
          <Input id="help-search" type="search" value={text} placeholder={t("help.searchPlaceholder")} onChange={(e) => setText(e.target.value)} />
        </div>
        <Button type="submit">
          <Search aria-hidden /> {t("help.searchButton")}
        </Button>
      </form>

      <nav aria-label={t("help.categories")} className="mb-8">
        {categories.isLoading ? (
          <Skeleton className="h-9 w-full rounded-xl" />
        ) : (
          <ul className="flex flex-wrap gap-2">
            <li>
              <Button asChild size="sm" variant={category ? "outline" : "default"}>
                <Link to="/aide" aria-current={category ? undefined : "page"}>
                  {t("help.allCategories")}
                </Link>
              </Button>
            </li>
            {categories.data?.map((c) => (
              <li key={c.slug}>
                <Button asChild size="sm" variant={category === c.slug ? "default" : "outline"}>
                  <Link to={`/aide?category=${encodeURIComponent(c.slug)}`} aria-current={category === c.slug ? "page" : undefined}>
                    {c.name} ({c.article_count})
                  </Link>
                </Button>
              </li>
            ))}
          </ul>
        )}
      </nav>

      {!searching && faq.data && faq.data.pages[0].results.length > 0 && (
        <section className="mb-8" aria-labelledby="help-faq">
          <h2 id="help-faq" className="mb-3 text-lg font-bold">
            {t("help.faq")}
          </h2>
          <ul className="space-y-2">
            {faq.data.pages.flatMap((p) => p.results).map((a) => (
              <li key={a.slug}>
                <Link to={`/aide/${a.slug}`} className="block rounded-xl border bg-card p-3 text-sm font-semibold hover:bg-muted">
                  {a.title}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="help-articles">
        <h2 id="help-articles" className="mb-3 text-lg font-bold">
          {searching ? t("help.results") : t("help.articles")}
        </h2>
        {articles.isLoading ? (
          <div role="status" aria-busy className="space-y-3">
            <span className="sr-only">{t("help.loadingList")}</span>
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-16 w-full rounded-2xl" />
            ))}
          </div>
        ) : articles.isError ? (
          <ErrorState onRetry={() => void articles.refetch()} isRetrying={articles.isRefetching} />
        ) : items.length === 0 ? (
          <EmptyState icon={LifeBuoy} title={t("help.emptyTitle")} description={t("help.emptyText")} />
        ) : (
          <>
            <ul className="space-y-3">
              {items.map((a) => (
                <li key={a.slug}>
                  <Link to={`/aide/${a.slug}`} className="block rounded-2xl border bg-card p-4 shadow-soft hover:bg-muted/50">
                    <span className="block font-semibold">{a.title}</span>
                    <span className="block text-xs text-muted-foreground">{a.category.name}</span>
                    {a.summary && <span className="mt-1 block text-sm text-muted-foreground">{a.summary}</span>}
                  </Link>
                </li>
              ))}
            </ul>
            {articles.hasNextPage && (
              <div className="mt-4 text-center">
                <Button variant="outline" disabled={articles.isFetchingNextPage} onClick={() => void articles.fetchNextPage()}>
                  {t("help.loadMore")}
                </Button>
              </div>
            )}
          </>
        )}
      </section>

      <aside className="mt-10 flex flex-col items-start gap-3 rounded-2xl border bg-card p-5 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm font-medium">{t("help.contactHint")}</p>
        <div className="flex flex-wrap gap-2">
          <Button asChild>
            <Link to="/aide/contact">{t("help.contactCta")}</Link>
          </Button>
          {isAuthenticated && (
            <Button asChild variant="outline">
              <Link to="/aide/demandes">{t("help.myRequests")}</Link>
            </Button>
          )}
        </div>
      </aside>
    </AppShell>
  );
};

export default Help;

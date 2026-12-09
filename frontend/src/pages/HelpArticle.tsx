import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, LifeBuoy } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/common";
import { SafeMarkdown } from "@/components/help/SafeMarkdown";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useHelpArticle } from "@/hooks/use-support";
import { httpStatus } from "@/lib/errors";
import { formatLongDate } from "@/lib/format";

/** Article du centre d'aide. Le corps est un Markdown minimal rendu sans HTML brut (voir SafeMarkdown). */
const HelpArticle = () => {
  const { t } = useTranslation();
  const { slug } = useParams();
  const article = useHelpArticle(slug);

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4">
        <Link to="/aide">
          <ArrowLeft aria-hidden /> {t("help.back")}
        </Link>
      </Button>
      {article.isLoading ? (
        <div role="status" aria-busy className="space-y-3">
          <span className="sr-only">{t("states.loading")}</span>
          <Skeleton className="h-8 w-2/3" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : article.isError && httpStatus(article.error) === 404 ? (
        <EmptyState icon={LifeBuoy} title={t("help.articleNotFound")} />
      ) : article.isError || !article.data ? (
        <ErrorState onRetry={() => void article.refetch()} isRetrying={article.isRefetching} />
      ) : (
        <article className="max-w-3xl space-y-4">
          <p className="text-xs font-semibold uppercase text-muted-foreground">{article.data.category.name}</p>
          <h1 className="text-2xl font-extrabold md:text-3xl">{article.data.title}</h1>
          <SafeMarkdown source={article.data.body} />
          <p className="text-xs text-muted-foreground">{t("help.updatedAt", { date: formatLongDate(article.data.updated_at) })}</p>
          <div className="flex flex-wrap items-center gap-3 rounded-2xl border bg-card p-4">
            <p className="text-sm font-medium">{t("help.contactHint")}</p>
            <Button asChild size="sm">
              <Link to="/aide/contact">{t("help.contactCta")}</Link>
            </Button>
          </div>
        </article>
      )}
    </AppShell>
  );
};

export default HelpArticle;

import { useTranslation } from "react-i18next";
import { ErrorState } from "@/components/common";
import { SafeMarkdown } from "@/components/help/SafeMarkdown";
import { AppShell } from "@/components/layout/AppShell";
import { Skeleton } from "@/components/ui/skeleton";
import type { LegalKind } from "@/api/types";
import { splitLegalTitle, useLegalDocument } from "@/hooks/use-legal";
import { usePageMeta } from "@/hooks/use-page-meta";

const TITLE_KEYS: Record<LegalKind, string> = { cgu: "legal.cgu.title", confidentialite: "legal.confidentialite.title" };

/** CGU ou politique de confidentialité (ECA-04) : texte servi par l'API, rendu sans HTML injecté. */
const LegalPage = ({ kind }: { kind: LegalKind }) => {
  const { t } = useTranslation();
  const query = useLegalDocument(kind);
  const { title, rest } = query.data ? splitLegalTitle(query.data.body) : { title: null, rest: "" };
  const heading = title ?? t(TITLE_KEYS[kind]);
  usePageMeta({ title: heading });

  return (
    <AppShell>
      {query.isPending ? (
        <div role="status" aria-busy className="max-w-3xl space-y-3">
          <span className="sr-only">{t("states.loading")}</span>
          <Skeleton className="h-8 w-2/3" />
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      ) : query.isError || !query.data ? (
        <ErrorState description={t("legal.loadError")} onRetry={() => void query.refetch()} isRetrying={query.isRefetching} />
      ) : (
        <article className="max-w-3xl space-y-4">
          {/* La version figure dans le corps du document (ligne « Version … ») : pas de doublon en en-tête. */}
          <h1 className="text-2xl font-extrabold md:text-3xl">{heading}</h1>
          <SafeMarkdown source={rest} promoteHeadings />
        </article>
      )}
    </AppShell>
  );
};

export default LegalPage;

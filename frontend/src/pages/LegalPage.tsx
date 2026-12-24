import { useEffect, useRef } from "react";
import { Link, useNavigationType, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Archive, FileQuestion } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/common";
import { SafeMarkdown } from "@/components/help/SafeMarkdown";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { LegalKind } from "@/api/types";
import { LEGAL_PATHS, LEGAL_TITLE_KEYS, legalVersionPath, splitLegalTitle, useLegalDocument, useLegalHistory } from "@/hooks/use-legal";
import { usePageMeta } from "@/hooks/use-page-meta";
import { httpStatus } from "@/lib/errors";
import { cn } from "@/lib/utils";

/** Avertissement en tête d'une version qui n'est plus en vigueur. */
function ArchivedNotice({ kind, version }: { kind: LegalKind; version: string }) {
  const { t } = useTranslation();
  return (
    <div role="note" className="flex gap-3 rounded-xl border border-amber-500/60 bg-amber-50 p-4 text-sm text-amber-950 dark:bg-amber-950/40 dark:text-amber-100">
      <Archive className="mt-0.5 h-5 w-5 shrink-0" aria-hidden />
      <div>
        <p className="font-bold">{t("legalVersions.archivedTitle")}</p>
        <p>{t("legalVersions.archivedText", { version })}</p>
        <Link to={LEGAL_PATHS[kind]} className="inline-flex min-h-11 items-center font-semibold underline underline-offset-2 hover:no-underline">
          {t("legalVersions.readCurrent")}
        </Link>
      </div>
    </div>
  );
}

/** Versions publiées, sous le texte (aucun décalage de la lecture) ; rien s'il n'y en a qu'une ou si la liste est indisponible. */
function VersionList({ kind, displayed }: { kind: LegalKind; displayed?: string }) {
  const { t } = useTranslation();
  const { data } = useLegalHistory(kind);
  if (!data || data.versions.length < 2) return null;
  return (
    <nav aria-labelledby="legal-versions-title" className="mt-10 max-w-3xl border-t pt-6">
      <h2 id="legal-versions-title" className="font-bold">{t("legalVersions.title")}</h2>
      <ul className="mt-1 text-sm">
        {data.versions.map((version) => {
          const isCurrent = version === data.current;
          const isDisplayed = version === displayed;
          return (
            <li key={version}>
              <Link
                to={legalVersionPath(kind, isCurrent ? undefined : version)}
                aria-current={isDisplayed ? "page" : undefined}
                className={cn("inline-flex min-h-11 items-center", isDisplayed ? "font-bold text-foreground" : "text-primary underline underline-offset-2 hover:no-underline")}
              >
                {t(isCurrent ? "legalVersions.itemCurrent" : "legalVersions.item", { version })}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/**
 * CGU ou politique de confidentialité (ECA-04) : texte servi par l'API, rendu sans HTML injecté.
 * `?version=` affiche une version précise (ECA-04b) ; sans lui, la version en vigueur.
 */
const LegalPage = ({ kind }: { kind: LegalKind }) => {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const navigationType = useNavigationType();
  const requested = searchParams.get("version")?.trim() || undefined;
  const query = useLegalDocument(kind, requested);
  const { title, rest } = query.data ? splitLegalTitle(query.data.body) : { title: null, rest: "" };
  const heading = title ?? t(LEGAL_TITLE_KEYS[kind]);
  usePageMeta({ title: heading });

  // Changer de version ne change pas de page (ScrollManager n'agit pas) : on revient au titre du texte choisi
  const headingRef = useRef<HTMLHeadingElement>(null);
  const shown = useRef(requested);
  const isReady = !query.isPending;
  useEffect(() => {
    if (!isReady || shown.current === requested) return;
    shown.current = requested;
    if (navigationType === "POP") return;
    window.scrollTo(0, 0);
    headingRef.current?.focus({ preventScroll: true });
  }, [isReady, requested, navigationType]);

  const headingElement = (
    <h1 ref={headingRef} tabIndex={-1} className="text-2xl font-extrabold focus:outline-none md:text-3xl">
      {heading}
    </h1>
  );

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
      ) : query.data ? (
        <article className="max-w-3xl space-y-4">
          {/* La version figure dans le corps du document (ligne « Version … ») : pas de doublon en en-tête. */}
          {headingElement}
          {query.data.is_current === false && <ArchivedNotice kind={kind} version={query.data.version} />}
          <SafeMarkdown source={rest} promoteHeadings />
        </article>
      ) : requested && httpStatus(query.error) === 404 ? (
        <div className="max-w-3xl space-y-4">
          {headingElement}
          <div role="alert">
            <EmptyState
              icon={FileQuestion}
              title={t("legalVersions.notFoundTitle")}
              description={t("legalVersions.notFoundText")}
              action={
                <Button asChild className="min-h-11">
                  <Link to={LEGAL_PATHS[kind]}>{t("legalVersions.readCurrent")}</Link>
                </Button>
              }
            />
          </div>
        </div>
      ) : (
        <ErrorState description={t("legal.loadError")} onRetry={() => void query.refetch()} isRetrying={query.isRefetching} />
      )}
      <VersionList kind={kind} displayed={query.data?.version} />
    </AppShell>
  );
};

export default LegalPage;

import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LifeBuoy } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useMyTickets } from "@/hooks/use-support";
import { formatLongDate } from "@/lib/format";

/** « Mes demandes » au support (connecté). */
const SupportTickets = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const tickets = useMyTickets();
  const items = tickets.data?.pages.flatMap((p) => p.results) ?? [];

  return (
    <AppShell>
      <header className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div className="space-y-1">
          <h1 className="text-2xl font-extrabold md:text-3xl">{t("support.list.title")}</h1>
          <p className="text-sm text-muted-foreground">{t("support.list.description")}</p>
        </div>
        <Button asChild>
          <Link to="/aide/contact">{t("support.list.new")}</Link>
        </Button>
      </header>
      {!isAuthenticated ? (
        <EmptyState
          icon={LifeBuoy}
          title={t("support.list.loginRequired")}
          action={
            <Button asChild>
              <Link to="/login">{t("support.list.login")}</Link>
            </Button>
          }
        />
      ) : tickets.isLoading ? (
        <div role="status" aria-busy className="space-y-3">
          <span className="sr-only">{t("states.loading")}</span>
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-20 w-full rounded-2xl" />
          ))}
        </div>
      ) : tickets.isError ? (
        <ErrorState onRetry={() => void tickets.refetch()} isRetrying={tickets.isRefetching} />
      ) : items.length === 0 ? (
        <EmptyState icon={LifeBuoy} title={t("support.list.emptyTitle")} description={t("support.list.emptyText")} />
      ) : (
        <>
          <ul aria-label={t("support.list.aria")} className="space-y-3">
            {items.map((ticket) => (
              <li key={ticket.id}>
                <Link
                  to={`/aide/demandes/${ticket.id}`}
                  aria-label={t("support.list.openNamed", { reference: ticket.reference, subject: ticket.subject })}
                  className="block space-y-1 rounded-2xl border bg-card p-4 shadow-soft hover:bg-muted/50"
                >
                  <span className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline">{ticket.reference}</Badge>
                    <Badge>{t(`support.status.${ticket.status}`)}</Badge>
                  </span>
                  <span className="block font-semibold">{ticket.subject}</span>
                  <span className="block text-xs text-muted-foreground">
                    {t("support.list.lastActivity", { date: formatLongDate(ticket.last_activity_at) })}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {tickets.hasNextPage && (
            <div className="mt-4 text-center">
              <Button variant="outline" disabled={tickets.isFetchingNextPage} onClick={() => void tickets.fetchNextPage()}>
                {t("help.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </AppShell>
  );
};

export default SupportTickets;

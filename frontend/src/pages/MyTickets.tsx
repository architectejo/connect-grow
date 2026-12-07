import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2, Ticket } from "lucide-react";
import type { TicketStatus } from "@/api/types";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { TicketCard } from "@/components/events/TicketCard";
import { AccountShell } from "@/components/layout/AccountShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useMyTickets } from "@/hooks/use-events";
import { cn } from "@/lib/utils";

const FILTERS: (TicketStatus | "")[] = ["VALID", "USED", "CANCELLED", ""];

/** Mes billets : QR à présenter à l'entrée. Toujours lus sur le serveur (jamais en cache hors ligne). */
const MyTickets = () => {
  const { t } = useTranslation();
  const [status, setStatus] = useState<TicketStatus | "">("VALID");
  const { data: tickets = [], isLoading, isError, isFetching, refetch, hasNextPage, fetchNextPage, isFetchingNextPage } = useMyTickets(status);

  return (
    <AccountShell>
      <PageHeader eyebrow={t("events.eyebrow")} title={t("events.tickets.mineTitle")} description={t("events.tickets.mineDescription")} />

      <div role="group" aria-label={t("events.tickets.filter")} className="mb-6 flex flex-wrap gap-2">
        {FILTERS.map((value) => (
          <button
            key={value || "all"}
            type="button"
            aria-pressed={status === value}
            onClick={() => setStatus(value)}
            className={cn(
              "min-h-9 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              status === value ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
            )}
          >
            {value ? t(`events.ticket.filter.${value}`) : t("events.ticket.filter.ALL")}
          </button>
        ))}
      </div>

      {isLoading ? (
        <div className="grid gap-4 md:grid-cols-2">
          {Array.from({ length: 2 }, (_, i) => (
            <Skeleton key={i} className="h-96 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : tickets.length === 0 ? (
        <EmptyState
          icon={Ticket}
          title={t("events.tickets.mineEmpty")}
          description={t("events.tickets.mineEmptyHint")}
          action={
            <Button asChild>
              <Link to="/events">{t("events.tickets.discover")}</Link>
            </Button>
          }
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {tickets.map((ticket) => (
            <TicketCard key={ticket.id} ticket={ticket} />
          ))}
        </div>
      )}

      {hasNextPage && (
        <div className="mt-8 flex justify-center">
          <Button variant="outline" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
            {isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
            {t("events.loadMore")}
          </Button>
        </div>
      )}
    </AccountShell>
  );
};

export default MyTickets;

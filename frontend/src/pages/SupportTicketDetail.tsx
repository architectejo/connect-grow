import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, LifeBuoy } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { TicketThread } from "@/components/support/TicketThread";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useTicket } from "@/hooks/use-support";
import { httpStatus } from "@/lib/errors";

/** Détail d'une demande d'un membre (cible du lien de notification `/aide/demandes/<id>`). */
const SupportTicketDetail = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const { isAuthenticated } = useAuth();
  const ticket = useTicket(id);
  const status = httpStatus(ticket.error);

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4">
        <Link to="/aide/demandes">
          <ArrowLeft aria-hidden /> {t("support.thread.back")}
        </Link>
      </Button>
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
      ) : ticket.isLoading ? (
        <div role="status" aria-busy className="space-y-3">
          <span className="sr-only">{t("states.loading")}</span>
          <Skeleton className="h-24 w-full rounded-2xl" />
          <Skeleton className="h-24 w-full rounded-2xl" />
        </div>
      ) : status === 404 ? (
        <EmptyState icon={LifeBuoy} title={t("support.errors.notFound")} />
      ) : ticket.isError || !ticket.data ? (
        <ErrorState onRetry={() => void ticket.refetch()} isRetrying={ticket.isRefetching} />
      ) : (
        <div className="max-w-3xl">
          <TicketThread ticket={ticket.data} />
        </div>
      )}
    </AppShell>
  );
};

export default SupportTicketDetail;

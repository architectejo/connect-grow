import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft } from "lucide-react";
import { ErrorState } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { TicketThread } from "@/components/support/TicketThread";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useGuestTicket } from "@/hooks/use-support";
import { httpStatus } from "@/lib/errors";
import { guestToken } from "@/lib/support";

/** Suivi d'une demande de visiteur par code de suivi (en-tête X-Support-Token). */
const SupportGuestTicket = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const [token, setToken] = useState<string | null>(() => (id ? guestToken.get(id) : null));
  const [draft, setDraft] = useState("");
  const ticket = useGuestTicket(id, token);
  const invalid = ticket.isError && httpStatus(ticket.error) === 404;

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4">
        <Link to="/aide">
          <ArrowLeft aria-hidden /> {t("help.back")}
        </Link>
      </Button>
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-extrabold md:text-3xl">{t("support.guest.title")}</h1>
      </header>
      {!token || invalid ? (
        <form
          className="max-w-md space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!draft.trim() || !id) return;
            guestToken.set(id, draft.trim());
            setToken(draft.trim());
          }}
        >
          <p className="text-sm text-muted-foreground">{t("support.guest.description")}</p>
          <Label htmlFor="guest-token-input">{t("support.guest.tokenLabel")}</Label>
          <Input id="guest-token-input" value={draft} onChange={(e) => setDraft(e.target.value)} autoComplete="off" className="font-mono" />
          {invalid && (
            <p role="alert" className="text-sm text-destructive">
              {t("support.guest.invalid")}
            </p>
          )}
          <Button type="submit">{t("support.guest.open")}</Button>
        </form>
      ) : ticket.isLoading ? (
        <div role="status" aria-busy className="space-y-3">
          <span className="sr-only">{t("states.loading")}</span>
          <Skeleton className="h-24 w-full rounded-2xl" />
        </div>
      ) : ticket.isError || !ticket.data ? (
        <ErrorState onRetry={() => void ticket.refetch()} isRetrying={ticket.isRefetching} />
      ) : (
        <div className="max-w-3xl">
          <TicketThread ticket={ticket.data} token={token} />
        </div>
      )}
    </AppShell>
  );
};

export default SupportGuestTicket;

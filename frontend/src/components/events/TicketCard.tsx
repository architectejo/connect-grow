import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarDays, MapPin } from "lucide-react";
import type { Ticket } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { eventPath, showsQr } from "@/lib/events";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { EventStatusBadge } from "./EventStatusBadge";
import { PdfDownloadButton } from "./PdfDownloadButton";
import { TicketQr } from "./TicketQr";

const TONE = {
  VALID: "bg-success/10 text-success",
  USED: "bg-muted text-foreground",
  CANCELLED: "bg-destructive/10 text-destructive",
} as const;

/** Statut du BILLET (indépendant de celui de la commande et de l'événement, règle 8). */
export function TicketStatusBadge({ status }: { status: Ticket["status"] }) {
  const { t } = useTranslation();
  return (
    <Badge variant="outline" className={cn("border-transparent", TONE[status])}>
      {t(`events.ticket.status.${status}`)}
    </Badge>
  );
}

/** Billet à présenter à l'entrée : QR affiché seulement tant que le billet est valide. */
export function TicketCard({ ticket }: { ticket: Ticket }) {
  const { t } = useTranslation();
  return (
    <article className="overflow-hidden rounded-2xl border bg-card shadow-soft">
      <div className="space-y-2 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <TicketStatusBadge status={ticket.status} />
          {ticket.event.status !== "PUBLISHED" && <EventStatusBadge status={ticket.event.status} />}
        </div>
        <h3 className="text-lg font-bold leading-snug">
          <Link to={eventPath(ticket.event.id)} className="hover:underline">
            {ticket.event.title}
          </Link>
        </h3>
        <p className="flex items-center gap-1.5 text-sm font-medium">
          <CalendarDays className="h-4 w-4 shrink-0 text-primary" aria-hidden />
          <time dateTime={ticket.event.starts_at}>{formatDateTime(ticket.event.starts_at)}</time>
        </p>
        <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
          <MapPin className="h-4 w-4 shrink-0" aria-hidden /> {ticket.event.venue_name}
        </p>
        <p className="text-sm">
          <span className="font-semibold">{ticket.ticket_type.name}</span>
          <span className="text-muted-foreground"> · {t("events.ticket.code")} </span>
          <span className="font-mono font-semibold tracking-wide">{ticket.code}</span>
        </p>
      </div>

      <div className="flex flex-col items-center gap-2 border-t border-dashed bg-muted/40 p-5">
        {showsQr(ticket) ? (
          <>
            <TicketQr token={ticket.qr_token as string} code={ticket.code} />
            <p className="max-w-xs text-center text-xs text-muted-foreground">{t("events.ticket.qrHint")}</p>
            <PdfDownloadButton
              url={`events/tickets/${ticket.id}/pdf/`}
              filename={`billet-${ticket.code}.pdf`}
              label={t("events.ticket.downloadPdf")}
              accessibleLabel={t("events.ticket.downloadPdfNamed", { code: ticket.code })}
            />
          </>
        ) : ticket.status === "USED" ? (
          <p role="status" className="text-center text-sm font-medium">
            {ticket.checked_in_at ? t("events.ticket.usedAt", { date: formatDateTime(ticket.checked_in_at) }) : t("events.ticket.used")}
          </p>
        ) : (
          <p role="status" className="text-center text-sm font-medium text-destructive">
            {t("events.ticket.cancelledText")}
          </p>
        )}
      </div>
    </article>
  );
}

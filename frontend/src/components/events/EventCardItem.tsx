import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarDays, CalendarPlus, MapPin } from "lucide-react";
import type { EventCard } from "@/api/types";
import { ImageWithFallback } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { eventIcsUrl, eventPath, priceFromLabels } from "@/lib/events";
import { formatClockTime, formatDateTime, formatPrice } from "@/lib/format";
import { EventCategoryBadge } from "./EventCategoryBadge";
import { EventStatusBadge } from "./EventStatusBadge";

interface EventCardItemProps {
  event: EventCard;
  /** Filtres de l'adresse de la liste (`?category=…`) : la fiche les rend à son lien « Tous les événements ». */
  listSearch?: string;
}

/** Carte d'événement : tout le bloc mène à la fiche ; le lien d'agenda reste un second lien distinct (clavier). */
export function EventCardItem({ event, listSearch }: EventCardItemProps) {
  const { t } = useTranslation();
  const prices = priceFromLabels(event, formatPrice);
  const place = [event.venue_name, event.commune?.name, event.city.name].filter(Boolean).join(", ");

  return (
    <article className="group relative flex flex-col overflow-hidden rounded-2xl border bg-card shadow-soft transition-shadow focus-within:ring-2 focus-within:ring-ring hover:shadow-lifted">
      <ImageWithFallback src={event.image} alt="" wrapperClassName="aspect-[16/9]" className="h-full w-full object-cover" fallbackIcon={CalendarDays} />
      <div className="flex flex-1 flex-col gap-2 p-4">
        <div className="flex flex-wrap items-center gap-1.5">
          {event.status !== "PUBLISHED" && <EventStatusBadge status={event.status} />}
          <EventCategoryBadge category={event.category} />
          {event.is_free && <Badge variant="secondary">{t("events.free")}</Badge>}
          {event.sold_out && <Badge variant="outline">{t("events.soldOut")}</Badge>}
        </div>
        <h3 className="text-lg font-bold leading-snug group-hover:text-primary">
          <Link to={eventPath(event.id)} state={listSearch ? { listSearch } : undefined} className="outline-none after:absolute after:inset-0 after:content-['']">
            {event.title}
          </Link>
        </h3>
        <p className="flex items-center gap-1.5 text-sm font-medium">
          <CalendarDays className="h-4 w-4 shrink-0 text-primary" aria-hidden />
          <time dateTime={event.starts_at}>{formatDateTime(event.starts_at)}</time>
          <span className="text-muted-foreground">
            {t("events.until", { time: formatClockTime(event.ends_at) })}
          </span>
        </p>
        <p className="flex items-start gap-1.5 text-sm text-muted-foreground">
          <MapPin className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>{place}</span>
        </p>
        <p className="text-sm text-muted-foreground">{t("events.by", { name: event.organizer.display_name })}</p>
        <div className="mt-auto flex items-center justify-between gap-2 pt-2">
          <p className="font-display text-sm font-bold tabular-nums">
            {event.is_free ? t("events.free") : prices.length > 0 ? t("events.priceFrom", { price: prices.join(" · ") }) : ""}
          </p>
          {event.status !== "CANCELLED" && (
            <a
              href={eventIcsUrl(event.id)}
              className="relative z-10 inline-flex min-h-9 items-center gap-1 rounded-lg px-2 text-xs font-semibold text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              aria-label={t("events.addToCalendarNamed", { title: event.title })}
            >
              <CalendarPlus className="h-4 w-4" aria-hidden />
              {t("events.addToCalendar")}
            </a>
          )}
        </div>
      </div>
    </article>
  );
}

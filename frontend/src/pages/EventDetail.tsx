import { Link, useLocation, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, CalendarDays, CalendarPlus, MapPin } from "lucide-react";
import { ErrorState, ImageWithFallback, ShareMenu, UserAvatar } from "@/components/common";
import { EventCategoryBadge } from "@/components/events/EventCategoryBadge";
import { EventStatusBadge } from "@/components/events/EventStatusBadge";
import { TicketPurchase } from "@/components/events/TicketPurchase";
import { AppShell } from "@/components/layout/AppShell";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useEvent } from "@/hooks/use-events";
import { eventIcsUrl, priceFromLabels } from "@/lib/events";
import { formatDateTime, formatPrice } from "@/lib/format";
import { httpStatus } from "@/lib/errors";
import { sellerPath } from "@/lib/post";
import { serverShareUrl, shareUrl } from "@/lib/share";
import NotFound from "./NotFound";

/** Fiche publique d'un événement : infos, lieu public (jamais de position précise), types de billets et achat. */
const EventDetailPage = () => {
  const { t } = useTranslation();
  const { id = "" } = useParams();
  // Venu de la liste : ses filtres sont rendus au lien de retour
  const listSearch = (useLocation().state as { listSearch?: string } | null)?.listSearch;
  const { data: event, isLoading, isError, error, refetch, isFetching } = useEvent(id);

  if (isError && httpStatus(error) === 404) return <NotFound />;
  const priceLabels = event ? priceFromLabels(event, formatPrice) : [];

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to={{ pathname: "/events", search: listSearch }}>
          <ArrowLeft aria-hidden /> {t("events.back")}
        </Link>
      </Button>

      {isLoading ? (
        <div className="space-y-4">
          <Skeleton className="aspect-[21/9] rounded-2xl" />
          <Skeleton className="h-10 w-2/3" />
          <Skeleton className="h-40 rounded-2xl" />
        </div>
      ) : isError || !event ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : (
        <div className="flex flex-col gap-5 lg:grid lg:grid-cols-[1fr_400px] lg:gap-8">
          {/* Mobile : les billets passent avant la description (order) ; `contents` rend les blocs de l'article à la colonne */}
          <article className="contents lg:block lg:space-y-5">
            <ImageWithFallback src={event.image} alt={event.title} wrapperClassName="aspect-[21/9] rounded-2xl" className="h-full w-full object-cover" fallbackIcon={CalendarDays} />
            <header className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <EventStatusBadge status={event.status} />
                <EventCategoryBadge category={event.category} />
                {event.is_free && <Badge variant="secondary">{t("events.free")}</Badge>}
                {event.sold_out && <Badge variant="outline">{t("events.soldOut")}</Badge>}
              </div>
              {priceLabels.length > 0 && event.status !== "CANCELLED" && (
                <p className="flex flex-wrap items-center gap-x-3 text-sm font-semibold lg:hidden">
                  <span>{t("events.priceFrom", { price: priceLabels.join(" · ") })}</span>
                  <a href="#billets" className="text-primary underline-offset-2 hover:underline">
                    {t("events.tickets.reserve")}
                  </a>
                </p>
              )}
              <div className="flex items-start justify-between gap-3">
                <h1 className="text-balance text-2xl font-extrabold md:text-3xl">{event.title}</h1>
                <ShareMenu
                  url={serverShareUrl("event", event.id, shareUrl(null, `/events/${event.id}`))}
                  title={event.title}
                  text={t("share.text", { title: event.title })}
                  label={t("share.eventLabel")}
                  className="shrink-0"
                />
              </div>
            </header>

            {event.status === "CANCELLED" && (
              <Alert variant="destructive" role="alert">
                <AlertTitle>{t("events.cancelledTitle")}</AlertTitle>
                <AlertDescription>{event.cancellation_message || t("events.cancelledText")}</AlertDescription>
              </Alert>
            )}
            {event.status === "POSTPONED" && (
              <Alert>
                <AlertTitle>{t("events.postponedTitle")}</AlertTitle>
                <AlertDescription>
                  {event.previous_starts_at ? t("events.postponedFrom", { date: formatDateTime(event.previous_starts_at) }) : t("events.postponedText")}
                </AlertDescription>
              </Alert>
            )}

            <dl className="space-y-3 rounded-2xl border bg-card p-5 text-sm shadow-soft">
              <div className="flex items-start gap-3">
                <CalendarDays className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden />
                <div>
                  <dt className="sr-only">{t("events.when")}</dt>
                  <dd className="font-semibold">
                    <time dateTime={event.starts_at}>{formatDateTime(event.starts_at)}</time>
                    {" — "}
                    <time dateTime={event.ends_at}>{formatDateTime(event.ends_at)}</time>
                  </dd>
                  {event.status !== "CANCELLED" && (
                    <dd>
                      <a href={eventIcsUrl(event.id)} className="mt-1 inline-flex min-h-9 items-center gap-1 font-semibold text-primary underline-offset-2 hover:underline">
                        <CalendarPlus className="h-4 w-4" aria-hidden /> {t("events.addToCalendar")}
                      </a>
                    </dd>
                  )}
                </div>
              </div>
              <div className="flex items-start gap-3">
                <MapPin className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden />
                <div>
                  <dt className="sr-only">{t("events.where")}</dt>
                  <dd className="font-semibold">{event.venue_name}</dd>
                  {event.address && <dd className="text-muted-foreground">{event.address}</dd>}
                  <dd className="text-muted-foreground">{[event.commune?.name, event.city.name].filter(Boolean).join(", ")}</dd>
                </div>
              </div>
              <div className="flex items-center gap-3">
                <UserAvatar src={event.organizer.photo} name={event.organizer.display_name} size="sm" shape="square" />
                <div>
                  <dt className="text-xs text-muted-foreground">{t("events.organizedBy")}</dt>
                  <dd className="font-semibold">
                    <Link to={sellerPath(event.organizer.type, event.organizer.id)} className="hover:underline">
                      {event.organizer.display_name}
                    </Link>
                  </dd>
                </div>
              </div>
            </dl>

            <section aria-labelledby="about-title" className="order-2 lg:order-none">
              <h2 id="about-title" className="mb-2 font-display text-lg font-bold">
                {t("events.about")}
              </h2>
              <p className="whitespace-pre-line text-sm leading-relaxed text-muted-foreground">{event.description}</p>
            </section>
          </article>

          {event.status !== "CANCELLED" && (
            <aside className="order-1 lg:sticky lg:top-28 lg:order-none lg:self-start">
              <TicketPurchase event={event} />
            </aside>
          )}
        </div>
      )}
    </AppShell>
  );
};

export default EventDetailPage;

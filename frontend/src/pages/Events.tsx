import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarDays, List, Loader2, Ticket } from "lucide-react";
import type { City, EventFilters } from "@/api/types";
import { SponsoredResults } from "@/components/billing/SponsoredResults";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { EventCardItem } from "@/components/events/EventCardItem";
import { EventCategoryFilter } from "@/components/events/EventCategoryFilter";
import { OrganizationFilterBanner } from "@/components/organization-page/OrganizationFilterBanner";
import { MonthCalendar } from "@/components/events/MonthCalendar";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/AuthContext";
import { useEventCalendar, useEvents } from "@/hooks/use-events";
import { useCities } from "@/hooks/use-marketplace";
import { currentMonth, formatDayLabel, groupByDay, isCategoryParam, isFieldRefused } from "@/lib/events";
import { isUuid, organizationFromSearch } from "@/lib/organization-filter";
import { cn } from "@/lib/utils";

const ALL = "all";
type View = "list" | "calendar";

function Chip({ selected, onClick, children }: { selected: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      className={cn(
        "min-h-9 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        selected ? "border-primary bg-primary text-primary-foreground" : "bg-card text-muted-foreground hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{children}</div>;
}

const SkeletonGrid = () => (
  <Grid>
    {Array.from({ length: 6 }, (_, i) => (
      <Skeleton key={i} className="h-72 rounded-2xl" />
    ))}
  </Grid>
);

/** Événements : liste à venir ou passée, ou calendrier mensuel d'une ville. Public (aucune connexion requise). */
const Events = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const citiesQuery = useCities();
  const cities = citiesQuery.data ?? [];
  const [searchParams, setSearchParams] = useSearchParams();
  const { search } = useLocation();
  // Filtre posé par la page publique d'une organisation (liste et calendrier)
  const organization = organizationFromSearch(searchParams);
  // La catégorie vit dans l'adresse : le lien se partage et survit au retour arrière
  const category = searchParams.get("category")?.trim() ?? "";
  const [categoryUnknown, setCategoryUnknown] = useState(false);
  const [chosenView, setView] = useState<View>("list");
  const view: View = chosenView;
  const [city, setCity] = useState("");
  const [commune, setCommune] = useState("");
  const [freeOnly, setFreeOnly] = useState(false);
  const [past, setPast] = useState(false);
  const [month, setMonth] = useState(() => currentMonth());
  const [selectedDay, setSelectedDay] = useState<string | null>(null);

  const defaultCity: City | undefined = cities.find((c) => c.name === "Kinshasa") ?? cities[0];
  const activeCity = city || (view === "calendar" ? (defaultCity?.id ?? "") : "");
  const communes = cities.find((c) => c.id === activeCity)?.communes ?? [];
  const free = freeOnly ? "true" : "";
  // Emplacements « Sponsorisé » : seulement sur les événements à venir, et jamais avec un filtre que le serveur
  // n'applique pas aux emplacements (gratuit, organisation)
  const sponsorable = !past && !freeOnly && !organization;

  const filters = useMemo<EventFilters>(
    () => ({ city: activeCity, commune, free, when: past ? "past" : "upcoming", organization, category }),
    [activeCity, commune, free, past, organization, category],
  );
  const list = useEvents(filters, view === "list" && (!organization || isUuid(organization)));
  const calendar = useEventCalendar({ city: view === "calendar" ? activeCity : "", month, commune, free, organization, category });

  const counts = useMemo(
    () => Object.fromEntries((calendar.data?.days ?? []).map((d) => [d.date, d.events.length])),
    [calendar.data],
  );
  const monthDays = (calendar.data?.days ?? []).filter((d) => !selectedDay || d.date === selectedDay);

  const changeCity = (value: string) => {
    setCity(value === ALL ? "" : value);
    setCommune("");
    setSelectedDay(null);
  };

  const writeCategory = useCallback(
    (slug: string) => {
      setSelectedDay(null);
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (slug) next.set("category", slug);
          else next.delete("category");
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );
  // Lien périmé ou mal recopié : le serveur répond 400 sur `category`, on revient à toutes les catégories en le disant
  const categoryRefused = !!category && isFieldRefused(view === "list" ? list.error : calendar.error, "category");
  useEffect(() => {
    if (!categoryRefused) return;
    setCategoryUnknown(true);
    writeCategory("");
  }, [categoryRefused, writeCategory]);
  // Une catégorie désactivée reste filtrable : son nom vient alors des événements trouvés
  const found = view === "list" ? list.data?.events : calendar.data?.days.flatMap((d) => d.events);
  const categoryName = found?.find((e) => isCategoryParam(e.category, category))?.category?.name;

  return (
    <AppShell>
      <PageHeader
        eyebrow={t("events.eyebrow")}
        title={t("events.title")}
        description={t("events.description")}
        actions={
          isAuthenticated && (
            <Button asChild variant="outline">
              <Link to="/events/tickets">
                <Ticket aria-hidden /> {t("events.myTickets")}
              </Link>
            </Button>
          )
        }
      />

      <OrganizationFilterBanner organization={organization} />
      <div className="mb-6 space-y-4">
        <div role="group" aria-label={t("events.view.label")} className="flex flex-wrap gap-2">
          <Chip selected={view === "list"} onClick={() => setView("list")}>
            {t("events.view.list")}
          </Chip>
          <Chip selected={view === "calendar"} onClick={() => setView("calendar")}>
            {t("events.view.calendar")}
          </Chip>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
          <EventCategoryFilter
            value={category}
            knownName={categoryName}
            onChange={(slug) => {
              setCategoryUnknown(false);
              writeCategory(slug);
            }}
          />
          <div className="space-y-1.5 sm:w-56">
            <Label htmlFor="events-city" className="text-sm font-semibold">
              {t("events.filters.city")}
            </Label>
            <Select value={activeCity || ALL} onValueChange={changeCity}>
              <SelectTrigger id="events-city" className="h-12 rounded-xl bg-card">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {view === "list" && <SelectItem value={ALL}>{t("events.filters.allCities")}</SelectItem>}
                {cities.map((c) => (
                  <SelectItem key={c.id} value={c.id}>
                    {c.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5 sm:w-56">
            <Label htmlFor="events-commune" className="text-sm font-semibold">
              {t("events.filters.commune")}
            </Label>
            <Select
              value={commune || ALL}
              onValueChange={(value) => {
                setCommune(value === ALL ? "" : value);
                setSelectedDay(null);
              }}
              disabled={communes.length === 0}
            >
              <SelectTrigger id="events-commune" className="h-12 rounded-xl bg-card">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>{t("events.filters.allCommunes")}</SelectItem>
                {communes.map((c) => (
                  <SelectItem key={c.id} value={c.id}>
                    {c.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div role="group" aria-label={t("events.filters.more")} className="flex flex-wrap gap-2">
            <Chip selected={freeOnly} onClick={() => setFreeOnly((v) => !v)}>
              {t("events.filters.freeOnly")}
            </Chip>
            {view === "list" && (
              <Chip selected={past} onClick={() => setPast((v) => !v)}>
                {t("events.filters.past")}
              </Chip>
            )}
          </div>
        </div>
        <div aria-live="polite">{categoryUnknown && !category && <p className="text-sm text-muted-foreground">{t("events.filters.unknownCategory")}</p>}</div>
      </div>

      {view === "list" ? (
        list.isLoading || categoryRefused ? (
          <SkeletonGrid />
        ) : list.isError ? (
          <ErrorState onRetry={() => list.refetch()} isRetrying={list.isFetching} />
        ) : (list.data?.events.length ?? 0) === 0 ? (
          <EmptyState icon={CalendarDays} title={t("events.empty")} description={t("events.emptyHint")} />
        ) : (
          <>
            <p className="mb-3 text-sm text-muted-foreground" aria-live="polite">
              {t("events.count", { count: list.data?.count ?? 0 })}
            </p>
            <Grid>
              {sponsorable ? (
                <SponsoredResults
                  surface="events"
                  items={list.data?.events ?? []}
                  excludeIds={[]}
                  city={activeCity}
                  commune={commune}
                  category={category}
                  complete={!list.hasNextPage}
                >
                  {(event) => <EventCardItem event={event} listSearch={search} />}
                </SponsoredResults>
              ) : (
                list.data?.events.map((event) => <EventCardItem key={event.id} event={event} listSearch={search} />)
              )}
            </Grid>
            {list.hasNextPage && (
              <div className="mt-8 flex justify-center">
                <Button variant="outline" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                  {list.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                  {t("events.loadMore")}
                </Button>
              </div>
            )}
          </>
        )
      ) : !activeCity && citiesQuery.isError ? (
        <ErrorState onRetry={() => citiesQuery.refetch()} isRetrying={citiesQuery.isFetching} />
      ) : !activeCity ? (
        <Skeleton className="h-96 rounded-2xl" />
      ) : (
        <div className="space-y-6">
          <MonthCalendar
            month={month}
            counts={counts}
            selectedDay={selectedDay}
            onSelectDay={setSelectedDay}
            onMonthChange={(m) => {
              setMonth(m);
              setSelectedDay(null);
            }}
            isFetching={calendar.isFetching}
          />
          {calendar.isLoading || categoryRefused ? (
            <SkeletonGrid />
          ) : calendar.isError && !calendar.data ? (
            <ErrorState onRetry={() => calendar.refetch()} isRetrying={calendar.isFetching} />
          ) : monthDays.length === 0 ? (
            <EmptyState icon={CalendarDays} title={t("events.calendar.empty")} description={t("events.calendar.emptyHint")} />
          ) : (
            <div className="space-y-6">
              {selectedDay && (
                <Button variant="ghost" size="sm" onClick={() => setSelectedDay(null)}>
                  {t("events.calendar.showMonth")}
                </Button>
              )}
              {monthDays.map((day) => (
                <section key={day.date} aria-labelledby={`day-${day.date}`}>
                  <h2 id={`day-${day.date}`} className="mb-3 text-base font-bold capitalize">
                    {formatDayLabel(day.date)}
                  </h2>
                  <Grid>
                    {day.events.map((event) => (
                      <EventCardItem key={`${day.date}-${event.id}`} event={event} listSearch={search} />
                    ))}
                  </Grid>
                </section>
              ))}
            </div>
          )}
        </div>
      )}
    </AppShell>
  );
};

export default Events;

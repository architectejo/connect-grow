import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, CalendarDays } from "lucide-react";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { PhotoField, type PhotoRemoval } from "@/components/common/PhotoField";
import { EventActions } from "@/components/events/EventActions";
import { EventForm } from "@/components/events/EventForm";
import { EventStaffPanel } from "@/components/events/EventStaffPanel";
import { EventStaffPanel } from "@/components/events/EventStaffPanel";
import { EventStatusBadge } from "@/components/events/EventStatusBadge";
import { EventSummaryPanel } from "@/components/events/EventSummaryPanel";
import { TrashEventButton } from "@/components/events/TrashEventButton";
import { TicketTypesPanel } from "@/components/events/TicketTypesPanel";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCreateEvent, useManagedEvent, useRemoveEventPhoto, useUpdateEvent } from "@/hooks/use-events";
import { canOrganize, describeEventError } from "@/lib/events";
import { httpStatus } from "@/lib/errors";

function Create() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const create = useCreateEvent();
  return (
    <>
      <PageHeader eyebrow={t("events.manage.title")} title={t("events.manage.createTitle")} description={t("events.manage.createDescription")} />
      <div className="max-w-2xl">
        <EventForm isPending={create.isPending} error={create.error} onSubmit={(values) => create.mutate(values, { onSuccess: (event) => navigate(`/events/manage/${event.id}`, { replace: true }) })} />
      </div>
    </>
  );
}

function Edit({ id }: { id: string }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const { data: event, isLoading, isError, error, refetch, isFetching } = useManagedEvent(id);
  const update = useUpdateEvent(id);
  const removePhoto = useRemoveEventPhoto(id);

  if (isLoading) return <Skeleton className="h-96 rounded-2xl" />;
  if (isError && httpStatus(error) === 404) {
    return <AccessDenied title={t("events.manage.notFoundTitle")} description={t("events.manage.notFound")} action={<Button asChild variant="outline"><Link to="/events/manage">{t("events.manage.backToList")}</Link></Button>} />;
  }
  // Relecture en échec avec une fiche déjà affichée : elle reste, la saisie en cours ne se perd pas
  if (!event) return <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />;

  const canEdit = canOrganize(active, "edit");
  const photoRemoval: PhotoRemoval = {
    run: (done) => removePhoto.mutate(undefined, { onSettled: done }),
    isPending: removePhoto.isPending,
    isSuccess: removePhoto.isSuccess,
    reset: removePhoto.reset,
    error: removePhoto.isError ? describeEventError(removePhoto.error) : null,
  };
  return (
    <div className="space-y-6">
      <PageHeader eyebrow={<EventStatusBadge status={event.status} />} title={event.title} className="mb-0" />
      {update.isSuccess && (
        <Alert role="status">
          <AlertDescription>{t("events.manage.saved")}</AlertDescription>
        </Alert>
      )}
      {event.status === "CANCELLED" ? (
        <>
          <Alert variant="destructive">
            <AlertDescription>{t("events.manage.cancelledNote")}</AlertDescription>
          </Alert>
          {canEdit && (event.image || removePhoto.isSuccess) && (
            <section aria-label={t("events.manage.photo")} className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
              <PhotoField id="event-image" label={t("events.manage.photo")} saved={event.image} removal={photoRemoval} fallbackIcon={CalendarDays} />
              {event.image && <p className="text-sm text-muted-foreground">{t("events.manage.photoStillRemovable")}</p>}
            </section>
          )}
          <TrashEventButton event={event} />
        </>
      ) : (
        <div className="grid gap-6 xl:grid-cols-[1fr_420px]">
          <section aria-labelledby="form-title" className="rounded-2xl border bg-card p-5 shadow-soft">
            <h2 id="form-title" className="mb-4 font-display text-lg font-bold">
              {t("events.manage.details")}
            </h2>
            {canEdit ? (
              <EventForm key={event.status} event={event} isPending={update.isPending} error={update.error} photoRemoval={photoRemoval} onSubmit={(values, onSaved) => update.mutate(values, { onSuccess: () => { onSaved(); removePhoto.reset(); } })} />
            ) : (
              <p className="text-sm text-muted-foreground">{t("events.manage.readOnly")}</p>
            )}
          </section>
          <div className="space-y-6">
            <EventActions event={event} />
            <TicketTypesPanel event={event} canEdit={canEdit} />
            <EventStaffPanel event={event} />
          </div>
        </div>
      )}
      {event.status !== "DRAFT" && <EventSummaryPanel eventId={event.id} />}
    </div>
  );
}

/** Création (`/events/manage/new`) et gestion (`/events/manage/:id`) d'un événement du profil actif. */
const EventEditor = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const { active } = useActiveContext();
  const allowed = canOrganize(active, id ? "view" : "create");
  // Profil organisateur, mais création fermée (rôle en lecture, publication bloquée) : ne pas conseiller de changer de profil
  const creationDenied = !allowed && canOrganize(active);

  return (
    <AccountShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to="/events/manage">
          <ArrowLeft aria-hidden /> {t("events.manage.backToList")}
        </Link>
      </Button>
      {!allowed ? (
        <AccessDenied title={creationDenied ? undefined : t("events.manage.deniedTitle")} description={t(creationDenied ? "events.manage.createDenied" : "events.manage.denied")} action={<Button asChild variant="outline"><Link to="/profiles">{t("events.manage.switchProfile")}</Link></Button>} />
      ) : id ? (
        <Edit key={id} id={id} />
      ) : (
        <Create />
      )}
    </AccountShell>
  );
};

export default EventEditor;

"""Interface publique du domaine `events` : événements, calendrier, billets et contrôle des entrées.

Règles tenues ici :
- un billet payant n'est émis que par l'événement `payments.payment_succeeded` (webhook signé ou interrogation
  authentifiée du fournisseur), jamais par la réponse de l'interface (règle 7) ; un billet gratuit est émis aussitôt ;
- quota vérifié sous le verrou de la ligne de l'événement (`lock_row`, première instruction) : pas de survente ;
- annulation : billets invalidés et DEMANDES de remboursement (événement `events.ticket_refund_required`) ; aucun
  argent n'est remboursé sans approbation du personnel financier ;
- corbeille : `live_events()` est le point de départ de toute lecture ; un événement commandé ne se supprime pas ;
- contrôle des entrées : `authorize_check_in()` est le SEUL point qui lit les désignations pour autoriser ; le droit est
  recalculé à chaque requête ;
- aucune commission (règle 6) : le montant payé est `prix x quantité`, reversé au bénéficiaire par le fournisseur ;
- autres domaines : uniquement leurs `services.py`.
"""
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, Throttled

from apps.catalog import services as catalog_services
from apps.common.contexts import (
    CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER, DENY_PERMISSION, DENY_RELATION, ContextDenied,
)
from apps.common.exception_handler import CodedAPIException
from apps.common.image_uploads import delete_image_after_commit
from apps.common.locking import LockTargetMissing, lock_row
from apps.common.promotion_targets import PromotionTargetInfo
from apps.common.utils import day_bounds, parse_uuid
from apps.identity import services as identity_services
from apps.moderation.services import audit_window as moderation_audit_window
from apps.moderation.services import record_audit
from apps.payments import services as payment_services
from apps.platform_core import features
from apps.platform_core.registry import PermanentEventError
from apps.platform_core.services import publish_event

from . import tokens
from .models import (
    Event, EventCategory, EventsSettings, EventStaffAssignment, Ticket, TicketOrder, TicketType,
)

logger = logging.getLogger(__name__)

PURPOSE_TICKET = 'ticket'
ORGANIZER_TYPES = (CONTEXT_ORGANIZATION, CONTEXT_PROVIDER)
# Capacités propres aux événements, déclarées dans `identity.capabilities`. Aucune mesure ciblée ne retire `CAP_CANCEL`,
# `CAP_DELETE` ni `CAP_CHECK_IN` : annuler ou retirer un événement (réduire l'exposition) et contrôler les entrées de
# billets déjà vendus restent possibles si la publication est bloquée.
CAP_CREATE = 'event.publish'  # créer un brouillon et le publier
CAP_EDIT = 'event.edit'
CAP_CANCEL = 'event.cancel'
CAP_DELETE = 'event.delete'  # corbeille : y mettre, restaurer, supprimer définitivement
CAP_CHECK_IN = 'event.check_in'  # contrôler les entrées et vérifier un billet
CAP_VIEW = 'event.view_internal'
CAP_MANAGE_STAFF = 'event.manage_staff'  # désigner et révoquer les contrôleurs
VIA_ROLE, VIA_STAFF = 'role', 'staff'  # source du droit de contrôle, portée au journal
REVENUE_ROLES = ('OWNER', 'ADMIN')
CALENDAR_LIMIT = 200
PURGE_BATCH = 200
ORDER_SWITCHES = ('events', 'ticketing')  # interrupteurs dont la garde de `platform_core` refuse une commande
HOLDING_STATUSES = (Ticket.VALID, Ticket.USED)
_SHORT_CODE = re.compile(r'^TKT-[ABCDEFGHJKMNPQRSTVWXYZ23456789]{8}$')  # alphabet de `new_ticket_code`


def get_settings() -> EventsSettings:
    return EventsSettings.get_solo()


def ticketing_switched_off() -> bool:
    """Le personnel a-t-il coupé un interrupteur qui refuse les commandes ? Même lecture que la garde centrale."""
    return bool(features.disabled_among(ORDER_SWITCHES))


def _error(detail, code, status=409, **extra):
    return CodedAPIException(detail, code, status, extra=extra or None)


def _field_error(field, message):
    return CodedAPIException({field: [message]}, 'invalid', 400)


# --- Lecture publique -----------------------------------------------------------------------------------------

def live_events():
    """Événements hors corbeille : SEUL point de départ des lectures (public, gestion, vente)."""
    return Event.objects.filter(deleted_at__isnull=True)


def public_queryset():
    """Événements publiés ou reportés d'organisateurs publics."""
    queryset = live_events().filter(status__in=Event.ON_SALE_STATUSES)
    # Organisations : sous-requête côté base (aucune liste d'identifiants relue à chaque appel, PERF-1).
    visible = Q(organizer_context_type=CONTEXT_ORGANIZATION,
                organizer_context_id__in=identity_services.public_organization_ids_queryset())
    # Prestataires : peu nombreux, évalués par lot (profil actif et compte public).
    # `order_by()` : le tri par défaut fausserait le `distinct`.
    providers = [(CONTEXT_PROVIDER, pk) for pk in queryset.order_by().filter(
        organizer_context_type=CONTEXT_PROVIDER).values_list('organizer_context_id', flat=True).distinct()]
    if providers:
        flags = identity_services.get_seller_context_public_flags(providers)
        public_providers = [pk for (_, pk) in providers if flags.get((CONTEXT_PROVIDER, pk))]
        if public_providers:
            visible |= Q(organizer_context_type=CONTEXT_PROVIDER, organizer_context_id__in=public_providers)
    return queryset.filter(visible)


def get_public_event(event_id) -> Event:
    """Fiche publique : publié, reporté, ou annulé après publication. Même 404 neutre pour tout refus."""
    event = live_events().filter(pk=event_id, published_at__isnull=False).first()
    if event is None or event.status == Event.DRAFT or not identity_services.is_seller_context_public(
            event.organizer_context_type, event.organizer_context_id):
        raise NotFound("Événement introuvable.")
    return event


def get_promotion_targets(ids) -> dict:
    """`{id: PromotionTargetInfo}` des événements désignés, pour les promotions (ECA-08-S3). Lecture seule, nombre de
    requêtes constant ; un identifiant inconnu est absent. Promouvable : public et non terminé (ni corbeille, ni
    brouillon, ni annulé). Terminé sans retour : annulé ou date de fin passée."""
    events = list(Event.objects.filter(pk__in=list(ids)))
    if not events:
        return {}
    now = timezone.now()
    public = set(public_queryset().filter(pk__in=[e.pk for e in events], ends_at__gt=now).values_list('pk', flat=True))
    return {
        e.pk: PromotionTargetInfo(
            id=e.pk, owner_context_type=e.organizer_context_type, owner_context_id=e.organizer_context_id,
            title=e.title, image_url=e.image.url if e.image else None, city_id=e.city_id, commune_id=e.commune_id,
            category_id=e.category_id, date=e.starts_at, is_promotable=e.pk in public,
            is_ended=e.status == Event.CANCELLED or e.ends_at <= now, is_removed=e.deleted_at is not None,
        )
        for e in events
    }


def month_bounds(month: date):
    first = month.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return day_bounds(first)[0], day_bounds(following)[0]


def parse_month(raw):
    if not raw:
        return timezone.localdate().replace(day=1)
    try:
        if len(raw) != 7:
            raise ValueError
        parsed = datetime.strptime(raw, '%Y-%m').date()
        if not 2000 <= parsed.year <= 2100:
            raise ValueError
    except ValueError:
        raise _field_error('month', "Format attendu : AAAA-MM.") from None
    return parsed


def resolve_city(raw):
    parsed = parse_uuid(raw)
    if parsed is None and raw:
        parsed = catalog_services.get_city_id_by_slug(raw)
    if parsed is None or not catalog_services.city_exists(parsed):
        raise _field_error('city', "Ville inconnue.")
    return parsed


def active_categories():
    """Catégories proposées, dans l'ordre réglé au back-office."""
    return EventCategory.objects.filter(is_active=True)


def get_category_id_by_slug(slug):
    return EventCategory.objects.filter(slug=(slug or '').lower()).values_list('id', flat=True).first()


def resolve_category(raw):
    """Catégorie d'un filtre (UUID ou slug). Désactivée, elle reste filtrable : des événements la portent encore."""
    parsed = parse_uuid(raw)
    category_id = (EventCategory.objects.filter(pk=parsed).values_list('id', flat=True).first() if parsed
                   else get_category_id_by_slug(raw))
    if category_id is None:
        raise _field_error('category', "Catégorie inconnue.")
    return category_id


def filter_free(queryset, free: bool):
    paid = TicketType.objects.filter(is_active=True, price__gt=0).values('event_id')
    return queryset.exclude(pk__in=paid) if free else queryset.filter(pk__in=paid)


def calendar_days(events, month: date) -> list:
    """`[(jour, [événements])]` : un événement de plusieurs jours figure sur chacun de ses jours du mois."""
    start, end = month_bounds(month)
    first, last = timezone.localtime(start).date(), timezone.localtime(end).date() - timedelta(days=1)
    days = {}
    for event in events:
        day = max(timezone.localtime(event.starts_at).date(), first)
        # Une fin à minuit pile n'ajoute pas le lendemain.
        stop = min(timezone.localtime(event.ends_at - timedelta(seconds=1)).date(), last)
        while day <= stop:
            days.setdefault(day, []).append(event)
            day += timedelta(days=1)
    return sorted(days.items())


def committed_by_type(type_ids, now=None) -> dict:
    """`{type: (vendus, réservés)}` en deux requêtes."""
    now = now or timezone.now()
    sold = dict(Ticket.objects.filter(ticket_type_id__in=type_ids, status__in=HOLDING_STATUSES)
                .values_list('ticket_type_id').annotate(n=Count('id')))
    held = dict(TicketOrder.objects.filter(
        ticket_type_id__in=type_ids, status=TicketOrder.PENDING_PAYMENT, reserved_until__gt=now,
    ).values_list('ticket_type_id').annotate(n=Sum('quantity')))
    return {type_id: (sold.get(type_id, 0), held.get(type_id, 0)) for type_id in type_ids}


def _remaining(ticket_type, now=None, exclude_order_id=None) -> int:
    """Places libres. À appeler sous le verrou de l'événement pour décider d'une vente."""
    now = now or timezone.now()
    sold = Ticket.objects.filter(ticket_type=ticket_type, status__in=HOLDING_STATUSES).count()
    holds = TicketOrder.objects.filter(
        ticket_type=ticket_type, status=TicketOrder.PENDING_PAYMENT, reserved_until__gt=now)
    if exclude_order_id:
        holds = holds.exclude(pk=exclude_order_id)
    held = holds.aggregate(n=Sum('quantity'))['n'] or 0
    return max(ticket_type.quota - sold - held, 0)


def is_on_sale(ticket_type, now=None) -> bool:
    now = now or timezone.now()
    return (ticket_type.is_active and (ticket_type.sales_start is None or ticket_type.sales_start <= now)
            and (ticket_type.sales_end is None or ticket_type.sales_end > now))


# --- Organisateur ------------------------------------------------------------------------------------------------

def ensure_organizer_context(ctx):
    if ctx.type not in ORGANIZER_TYPES:
        raise _error("Choisissez une organisation ou votre profil prestataire pour gérer des événements.",
                     'organizer_context_required', 403)
    return ctx


def find_event(context_type, context_id, title):
    return live_events().filter(
        organizer_context_type=context_type, organizer_context_id=context_id, title=title).first()


def find_ticket_type_by_name(event_id, name):
    return TicketType.objects.filter(event_id=event_id, name=name).first()


def managed_events(ctx, trashed=False):
    """Événements du contexte : liste de gestion ou, à part, corbeille (dernier arrivé d'abord)."""
    if trashed:
        events = Event.objects.filter(deleted_at__isnull=False).order_by('-deleted_at', 'id')
    else:
        events = live_events().order_by('-starts_at', 'id')
    return events.filter(organizer_context_type=ctx.type, organizer_context_id=ctx.id)


def get_managed_event(user, event_id, capability, trashed=False, ignore_restrictions=False):
    """`(événement, contexte)` d'après le contexte DÉTENTEUR de l'événement (jamais l'en-tête). 404 pour un tiers et
    pour un événement en corbeille. `trashed=None` (vivants et corbeille) est réservé aux services de la corbeille ;
    `ignore_restrictions`, à la lecture et à la révocation des contrôleurs. Les désignations n'ouvrent rien ici."""
    events = Event.objects.all() if trashed is None else live_events()
    event = events.filter(pk=event_id).first()
    if event is None:
        raise NotFound("Événement introuvable.")
    try:
        ctx = identity_services.authorize_on(
            user, event.organizer_context_type, event.organizer_context_id, capability,
            ignore_restrictions=ignore_restrictions)
    except ContextDenied as exc:
        if exc.get_codes() == DENY_RELATION:
            raise NotFound("Événement introuvable.") from None
        raise
    return event, ctx


def _lock_event(event_id):
    """Première instruction de la transaction. Un événement supprimé entre-temps est introuvable, pas une erreur 500."""
    try:
        lock_row(Event, event_id)
    except LockTargetMissing:
        raise NotFound("Événement introuvable.") from None


def _locked_managed_event(user, event_id, capability, trashed=False, ignore_restrictions=False):
    """Dans une transaction : verrou de l'événement puis autorisation refaite (écriture sensible)."""
    _lock_event(event_id)
    return get_managed_event(user, event_id, capability, trashed, ignore_restrictions)


def _audit(actor, action, target, event, details=''):
    record_audit(actor, action, target=target, details=details,
                 context=(event.organizer_context_type, event.organizer_context_id))


def _check_content(data, event=None):
    """Contrôles communs à la création et à la modification (référentiels, dates, produits interdits)."""
    def value(name):
        return data[name] if name in data else getattr(event, name, None)

    city_id, commune_id = value('city_id'), value('commune_id')
    if not catalog_services.city_exists(city_id):
        raise _field_error('city_id', "Ville inconnue.")
    if commune_id and not catalog_services.commune_belongs_to_city(commune_id, city_id):
        raise _field_error('commune_id', "Cette commune n'appartient pas à la ville.")
    if 'category_id' in data:
        _check_category(data['category_id'], event)
    starts_at, ends_at = value('starts_at'), value('ends_at')
    if 'starts_at' in data or 'ends_at' in data:
        _check_dates(starts_at, ends_at)
    if catalog_services.find_forbidden_keywords(f"{value('title')} {value('description')}"):
        raise _field_error('title', "Le contenu contient un terme interdit.")


def _check_category(category_id, event=None):
    """Contrôlée seulement si elle change : un événement garde sa catégorie désactivée depuis."""
    if category_id == (event.category_id if event else None):
        return
    if category_id is None:
        if event.status != Event.DRAFT:
            raise _field_error('category_id', "Un événement publié garde une catégorie : changez-la sans la retirer.")
        return
    category = EventCategory.objects.filter(pk=category_id).first()
    if category is None:
        raise _field_error('category_id', "Catégorie inconnue.")
    if not category.is_active:
        raise _field_error('category_id', "Cette catégorie n'est plus proposée : choisissez-en une autre.")


def _check_dates(starts_at, ends_at):
    if starts_at <= timezone.now():
        raise _field_error('starts_at', "La date de début doit être dans le futur.")
    if ends_at <= starts_at:
        raise _field_error('ends_at', "La fin doit suivre le début.")


def create_event(user, ctx, data) -> Event:
    ensure_organizer_context(ctx)
    identity_services.authorize_on(user, ctx.type, ctx.id, CAP_CREATE)
    _check_content(data)
    with transaction.atomic():
        event = Event(organizer_context_type=ctx.type, organizer_context_id=ctx.id, created_by_id=user.pk, **data)
        event.save()
        identity_services.authorize_on(user, ctx.type, ctx.id, CAP_CREATE)  # refaite sous transaction
        _audit(user, 'EVENT_CREATED', event, event)
    return event


def update_event(user, event_id, data) -> Event:
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_EDIT)
        photo_removal = data == {'image': None}  # réduit l'exposition : permis même annulé ou terminé
        if not photo_removal and (event.status == Event.CANCELLED or event.ends_at <= timezone.now()):
            raise _error("Cet événement ne peut plus être modifié.", 'event_not_editable')
        if event.status != Event.DRAFT:
            # Les détenteurs ont acheté pour une date et une ville : seul le report les change, en les prévenant.
            for name in ('starts_at', 'ends_at', 'city_id'):
                if name in data and data[name] != getattr(event, name):
                    raise _field_error(name, "Après publication, utilisez le report d'événement.")
            data = {k: v for k, v in data.items() if k not in ('starts_at', 'ends_at', 'city_id')}
        if data:
            if not photo_removal:
                _check_content(data, event)
            old_image = event.image
            for name, value in data.items():
                setattr(event, name, value)
            event.calendar_sequence += 1
            event.save()
            if 'image' in data:
                delete_image_after_commit(old_image, f"l'événement {event.pk}")
                # Rien à annoncer pour un brouillon (affiché nulle part) ni sans affiche avant comme après.
                if event.published_at is not None and (old_image or event.image):
                    publish_event('events.event_photo_changed', aggregate_type='event', aggregate_id=event.id,
                                  payload={'event_id': str(event.id)})
            _audit(user, 'EVENT_UPDATED', event, event, 'fields=' + ','.join(sorted(data)))
    return event


def publish(user, event_id) -> Event:
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_CREATE)
        if event.status != Event.DRAFT or event.starts_at <= timezone.now():
            raise _error("Seul un brouillon à venir peut être publié.", 'event_not_publishable')
        if not identity_services.is_seller_context_public(event.organizer_context_type, event.organizer_context_id):
            raise _error("L'organisateur n'est pas public : l'événement ne peut pas être publié.",
                         'organizer_not_public')
        if event.category_id is None:
            raise _field_error('category_id', "Choisissez une catégorie avant de publier.")
        event.status, event.published_at = Event.PUBLISHED, timezone.now()
        event.save(update_fields=['status', 'published_at', 'updated_at'])
        _audit(user, 'EVENT_PUBLISHED', event, event)
        publish_event('events.event_published', aggregate_type='event', aggregate_id=event.id, payload={
            'event_id': str(event.id), 'organizer_context_type': event.organizer_context_type,
            'organizer_context_id': str(event.organizer_context_id)})
    return event


def postpone(user, event_id, starts_at, ends_at) -> Event:
    """Reporte un événement publié : les billets restent valables, les détenteurs sont notifiés."""
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_EDIT)
        if event.status not in Event.ON_SALE_STATUSES or event.ends_at <= timezone.now():
            raise _error("Cet événement ne peut pas être reporté.", 'event_not_postponable')
        _check_dates(starts_at, ends_at)
        if (starts_at, ends_at) == (event.starts_at, event.ends_at):
            return event
        event.previous_starts_at = event.starts_at
        event.starts_at, event.ends_at, event.status = starts_at, ends_at, Event.POSTPONED
        event.calendar_sequence += 1
        event.save(update_fields=[
            'previous_starts_at', 'starts_at', 'ends_at', 'status', 'calendar_sequence', 'updated_at'])
        _audit(user, 'EVENT_POSTPONED', event, event)
        publish_event('events.event_postponed', aggregate_type='event', aggregate_id=event.id,
                      payload={'event_id': str(event.id), 'sequence': event.calendar_sequence})
    return event


def cancel(user, event_id, message='') -> Event:
    """Annule : billets invalidés, commandes annulées, demandes de remboursement ouvertes. Aucun argent ne bouge ici."""
    with transaction.atomic():
        event, ctx = _locked_managed_event(user, event_id, CAP_CANCEL)
        if event.status == Event.CANCELLED:
            return event  # rejeu : sans effet
        if (ctx.type != CONTEXT_PROVIDER and ctx.role not in REVENUE_ROLES
                and Ticket.objects.filter(event=event, status__in=HOLDING_STATUSES).exists()):
            # Des billets sont émis, payés ou gratuits : l'annulation prive des détenteurs et peut déclencher des
            # remboursements ; elle est réservée aux responsables (propriétaire, administrateur), pas aux éditeurs qui
            # ont pourtant `event.cancel`.
            raise CodedAPIException(
                "Seul un propriétaire ou un administrateur peut annuler un événement dont des billets ont été émis.",
                'DENY_PERMISSION', 403)
        if event.ends_at <= timezone.now():
            raise _error("Un événement terminé ne peut plus être annulé.", 'event_not_cancellable')
        now = timezone.now()
        event.status, event.cancelled_at = Event.CANCELLED, now
        event.cancellation_message = (message or '')[:500]
        event.calendar_sequence += 1
        event.save(update_fields=[
            'status', 'cancelled_at', 'cancellation_message', 'calendar_sequence', 'updated_at'])
        invalidated = Ticket.objects.filter(event=event, status=Ticket.VALID).update(
            status=Ticket.CANCELLED, updated_at=now)
        paid = list(TicketOrder.objects.filter(
            event=event, status=TicketOrder.CONFIRMED, total_amount__gt=0, payment_id__isnull=False,
            refund_requested_at__isnull=True))
        TicketOrder.objects.filter(
            event=event, status__in=(TicketOrder.CONFIRMED, TicketOrder.PENDING_PAYMENT),
        ).update(status=TicketOrder.CANCELLED, status_reason='event_cancelled', updated_at=now)
        for order in paid:
            _require_refund(order, 'event_cancelled', requested_by_id=user.pk)
        _audit(user, 'EVENT_CANCELLED', event, event,
               f'tickets_invalidated={invalidated}; refund_requests={len(paid)}')
        publish_event('events.event_cancelled', aggregate_type='event', aggregate_id=event.id,
                      payload={'event_id': str(event.id)})
    return event


def _require_refund(order, reason, *, payment_id=None, requested_by_id=None):
    """Demande (pas d'exécution) de remboursement : `payments` ouvre un objet `Refund` en attente d'approbation."""
    payment_id = payment_id or order.payment_id
    TicketOrder.objects.filter(pk=order.pk).update(
        refund_requested_at=timezone.now(), payment_id=payment_id, updated_at=timezone.now())
    publish_event('events.ticket_refund_required', aggregate_type='ticket_order', aggregate_id=order.id, payload={
        'order_id': str(order.id), 'payment_id': str(payment_id), 'reason_code': reason,
        'requested_by_id': str(requested_by_id) if requested_by_id else None,
    })


# --- Corbeille (ECA-06-S7) -----------------------------------------------------------------------------------------

def _refuse_if_ordered(event):
    """Toute commande compte, même annulée, expirée ou gratuite : elle garde la trace d'une vente, et un paiement peut
    encore être confirmé. Un billet appartient toujours à une commande."""
    if event.orders.exists():
        raise _error("Des billets de cet événement ont été commandés : il ne peut pas être supprimé, seulement annulé.",
                     'event_has_orders')


def _locked_trashed_event(user, event_id) -> Event:
    event, _ = _locked_managed_event(user, event_id, CAP_DELETE, trashed=None)
    if event.deleted_at is None:
        raise _error("Cet événement n'est pas dans la corbeille.", 'event_not_in_trash')
    return event


def move_to_trash(user, event_id) -> Event:
    """L'événement disparaît partout sauf de la corbeille ; son statut ne change pas."""
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_DELETE, trashed=None)
        if event.deleted_at is not None:
            return event  # rejeu : sans effet
        _refuse_if_ordered(event)
        event.deleted_at = timezone.now()
        event.save(update_fields=['deleted_at', 'updated_at'])
        _audit(user, 'EVENT_TRASHED', event, event, f'status={event.status}')
        if event.published_at is not None:  # un brouillon jamais publié n'était pas public
            publish_event('events.event_unlisted', aggregate_type='event', aggregate_id=event.id,
                          payload={'event_id': str(event.id), 'reason': 'trashed'})
    return event


def restore_from_trash(user, event_id) -> Event:
    """Rend l'état d'avant. Un événement en vente redevient public : c'est une publication, elle en exige le droit."""
    with transaction.atomic():
        event = _locked_trashed_event(user, event_id)
        if event.status in Event.ON_SALE_STATUSES:
            identity_services.authorize_on(
                user, event.organizer_context_type, event.organizer_context_id, CAP_CREATE)
            if event.ends_at <= timezone.now():
                raise _error("Cet événement est terminé : il ne peut plus être remis en ligne.", 'event_ended')
        event.deleted_at = None
        event.save(update_fields=['deleted_at', 'updated_at'])
        _audit(user, 'EVENT_RESTORED', event, event, f'status={event.status}')
    return event


def delete_permanently(user, event_id, confirmed) -> None:
    """Suppression immédiate, réservée à ce qui n'a jamais été public. Sinon, l'événement attend la purge : un organisateur
    ne doit pas pouvoir effacer aussitôt les preuves d'une annonce frauduleuse."""
    with transaction.atomic():
        event = _locked_trashed_event(user, event_id)
        if event.published_at is not None:
            raise _error("Cet événement a déjà été publié : il reste dans la corbeille jusqu'à sa suppression automatique.",
                         'event_was_published')
        if confirmed is not True:
            raise _error("Confirmez la suppression définitive.", 'confirmation_required', 400)
        _erase(event, user, 'EVENT_DELETED')


def _erase(event, actor, action):
    """Sous le verrou. L'audit reste ; les commandes et les billets, protégés aussi par la base (`PROTECT`), n'existent
    pas ici. L'affiche est effacée une fois la transaction validée."""
    _refuse_if_ordered(event)
    types = event.ticket_types.count()
    dates = '; '.join(f'{name}={value.isoformat() if value else None}' for name, value in (
        ('starts_at', event.starts_at), ('ends_at', event.ends_at), ('published_at', event.published_at)))
    _audit(actor, action, event, event,  # titre entre guillemets : son texte ne peut pas imiter un autre champ
           f'status={event.status}; ticket_types={types}; {dates}; title={json.dumps(event.title, ensure_ascii=False)}')
    delete_image_after_commit(event.image, f"l'événement {event.pk}")
    event_id = event.pk  # `delete()` remet la clé à vide
    event.ticket_types.all().delete()
    event.delete()
    publish_event('events.event_removed', aggregate_type='event', aggregate_id=event_id,
                  payload={'event_id': str(event_id), 'trashed_at': event.deleted_at.isoformat()})


def trash_due(now=None):
    """Événements dont le délai de corbeille, tel que réglé aujourd'hui, est écoulé."""
    limit = (now or timezone.now()) - timedelta(days=get_settings().trash_retention_days)
    return Event.objects.filter(deleted_at__lte=limit)


def _purge_one(event_id, due) -> bool:
    with transaction.atomic():
        try:
            lock_row(Event, event_id)
        except LockTargetMissing:
            return False  # supprimé par l'organisateur entre-temps
        event = due.filter(pk=event_id).first()
        if event is None:
            return False  # restauré entre-temps
        _erase(event, None, 'EVENT_PURGED')
    return True


def purge_trash(now=None) -> tuple:
    """`(supprimés, échecs)`. Une transaction par événement : un échec est journalisé, n'arrête pas les suivants et sera
    repris au passage d'après. Lots parcourus par clé croissante : un échec ne fait pas boucler."""
    due, purged, failed, last = trash_due(now), 0, 0, None
    while True:
        batch = due if last is None else due.filter(pk__gt=last)
        ids = list(batch.order_by('pk').values_list('pk', flat=True)[:PURGE_BATCH])
        if not ids:
            return purged, failed
        for event_id in ids:
            try:
                purged += _purge_one(event_id, due)
            except Exception:  # un événement en défaut ne doit pas bloquer la purge des autres
                failed += 1
                logger.exception("Purge de l'événement %s impossible", event_id)
        last = ids[-1]


# --- Types de billets ------------------------------------------------------------------------------------------

def _check_ticket_type(values):
    """`max_per_order` n'est contrôlé que s'il est fourni : un maximum abaissé ne bloque pas les types existants."""
    if 'max_per_order' in values and values['max_per_order'] > get_settings().max_tickets_per_order:
        raise _field_error('max_per_order', f"Au plus {get_settings().max_tickets_per_order} billets par commande.")
    if values.get('sales_start') and values.get('sales_end') and values['sales_end'] <= values['sales_start']:
        raise _field_error('sales_end', "La fin des ventes doit suivre leur début.")


def create_ticket_type(user, event_id, data) -> TicketType:
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_EDIT)
        if event.status == Event.CANCELLED or event.ends_at <= timezone.now():
            raise _error("Cet événement ne peut plus être modifié.", 'event_not_editable')
        if event.ticket_types.count() >= get_settings().max_ticket_types:
            raise _error("Nombre maximal de types de billets atteint.", 'ticket_type_limit_reached')
        data = {'max_per_order': get_settings().effective_default_max_per_order, **data}
        _check_ticket_type(data)
        ticket_type = TicketType.objects.create(event=event, **data)
        _audit(user, 'TICKET_TYPE_CREATED', ticket_type, event,
               f'price={ticket_type.price} {ticket_type.currency}; quota={ticket_type.quota}')
    return ticket_type


def update_ticket_type(user, event_id, ticket_type_id, data) -> TicketType:
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_EDIT)
        if event.status == Event.CANCELLED or event.ends_at <= timezone.now():
            raise _error("Cet événement ne peut plus être modifié.", 'event_not_editable')
        ticket_type = TicketType.objects.filter(pk=ticket_type_id, event=event).first()
        if ticket_type is None:
            raise NotFound("Type de billet introuvable.")
        changed = {k: v for k, v in data.items() if getattr(ticket_type, k) != v}
        if not changed:
            return ticket_type
        if {'price', 'currency'} & set(changed) and ticket_type.orders.exists():
            raise _error("Le prix et la devise ne changent plus après la première commande.", 'ticket_type_locked')
        sold, held = committed_by_type([ticket_type.pk])[ticket_type.pk]
        if changed.get('quota', ticket_type.quota) < sold + held:
            raise _error("Le quota ne peut pas être inférieur aux places vendues ou réservées.",
                         'quota_below_committed')
        _check_ticket_type({'sales_start': ticket_type.sales_start, 'sales_end': ticket_type.sales_end, **changed})
        details = '; '.join(f'{k}: {getattr(ticket_type, k)} -> {v}' for k, v in changed.items()
                            if k not in ('name', 'description'))
        for name, value in changed.items():
            setattr(ticket_type, name, value)
        ticket_type.save()
        _audit(user, 'TICKET_TYPE_UPDATED', ticket_type, event, details)
    return ticket_type


def summary(user, event_id) -> dict:
    event, ctx = get_managed_event(user, event_id, CAP_VIEW)
    types = list(event.ticket_types.all())
    committed = committed_by_type([t.pk for t in types])
    checked = dict(Ticket.objects.filter(event=event, status=Ticket.USED)
                   .values_list('ticket_type_id').annotate(n=Count('id')))
    rows = [{
        'id': str(t.pk), 'name': t.name, 'quota': t.quota, 'sold': committed[t.pk][0], 'held': committed[t.pk][1],
        'remaining': max(t.quota - sum(committed[t.pk]), 0), 'checked_in': checked.get(t.pk, 0),
    } for t in types]
    issued, entered = sum(r['sold'] for r in rows), sum(r['checked_in'] for r in rows)
    revenue = None
    if ctx.type == CONTEXT_PROVIDER or ctx.role in REVENUE_ROLES:
        revenue = [
            {'currency': currency, 'amount': str(total.quantize(Decimal('0.01')))}
            for currency, total in TicketOrder.objects.filter(
                event=event, status=TicketOrder.CONFIRMED, total_amount__gt=0,
            ).values_list('currency').annotate(total=Sum('total_amount')).order_by('currency')
        ]
    return {
        'event_id': str(event.pk), 'ticket_types': rows,
        'totals': {'issued': issued, 'checked_in': entered,
                   'attendance_rate': round(entered / issued, 2) if issued else 0},
        'revenue': revenue,
    }


# --- Achat ---------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class OrderResult:
    order: TicketOrder
    created: bool


def find_ticket_type(event_id, ticket_type_id) -> TicketType:
    ticket_type = TicketType.objects.filter(
        pk=ticket_type_id, event_id=event_id, event__in=live_events()).first()
    if ticket_type is None:
        raise NotFound("Type de billet introuvable.")
    return ticket_type


def is_free_type(event_id, ticket_type_id) -> bool:
    return find_ticket_type(event_id, ticket_type_id).price == 0


def _replay(existing, user, event_id, ticket_type_id, quantity, method, msisdn) -> OrderResult:
    """Même clé : mêmes paramètres exigés ; retransmet au besoin, sans jamais créer un second paiement."""
    if (existing.event_id, existing.ticket_type_id, existing.quantity) != (event_id, ticket_type_id, quantity):
        raise payment_services.IdempotencyConflict()
    if (existing.status == TicketOrder.PENDING_PAYMENT and method
            and existing.reserved_until > timezone.now()
            and (existing.payment_id is None or payment_services.needs_submission(existing.payment_id))):
        _pay(existing, existing.event, user, method, msisdn)
    existing.refresh_from_db()
    return OrderResult(existing, False)


def create_order(*, user, event_id, ticket_type_id, quantity, idempotency_key, method=None, msisdn='') -> OrderResult:
    """Commande des billets à titre personnel. Le prix vient de la base. Gratuit : billets émis aussitôt. Payant :
    places réservées, paiement créé (hors transaction), billets émis à la seule confirmation du fournisseur."""
    identity_services.authorize_on(user, CONTEXT_USER, user.pk, CAP_VIEW)  # garde de l'état du compte
    existing = TicketOrder.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
    if existing is not None:
        return _replay(existing, user, event_id, ticket_type_id, quantity, method, msisdn)

    config = get_settings()
    if not config.ticketing_enabled:
        raise _error("La billetterie est momentanément indisponible.", 'ticketing_disabled', 503)
    event = get_public_event(event_id)
    ticket_type = find_ticket_type(event.pk, ticket_type_id)
    free = ticket_type.price == 0
    if not free:
        if not method:
            raise _field_error('payment', "Ce champ est obligatoire.")
        # Avant toute réservation : interrupteurs, fournisseur et reversement direct (règle 9).
        payment_services.precheck_payment(purpose_type=PURPOSE_TICKET, currency=ticket_type.currency, method=method)

    with transaction.atomic():
        _lock_event(event.pk)
        existing = TicketOrder.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
        if existing is None:
            order = _reserve(user, event.pk, ticket_type.pk, quantity, idempotency_key, config)
    if existing is not None:
        return _replay(existing, user, event_id, ticket_type_id, quantity, method, msisdn)
    if not free:
        _pay(order, order.event, user, method, msisdn)
    order.refresh_from_db()
    return OrderResult(order, True)


def order_limit(ticket_type, config) -> int:
    """Quantité réellement acceptée par commande : le plus petit du plafond du type et du maximum général."""
    return min(ticket_type.max_per_order, config.max_tickets_per_order)


def _reserve(user, event_id, ticket_type_id, quantity, idempotency_key, config) -> TicketOrder:
    """Sous le verrou de l'événement : état, période de vente, plafonds et quota, relus puis écrits."""
    now = timezone.now()
    event = live_events().filter(pk=event_id).first()
    if event is None:
        raise NotFound("Événement introuvable.")  # mis à la corbeille avant le verrou
    ticket_type = TicketType.objects.get(pk=ticket_type_id)
    if event.status not in Event.ON_SALE_STATUSES or event.ends_at <= now:
        raise _error("Les billets de cet événement ne sont pas en vente.", 'event_not_on_sale')
    if not is_on_sale(ticket_type, now):
        raise _error("La vente de ce type de billet est fermée.", 'sales_closed')
    limit = order_limit(ticket_type, config)
    if not 1 <= quantity <= limit:
        raise _field_error('quantity', f"La quantité doit être comprise entre 1 et {limit}.")
    free = ticket_type.price == 0
    if free:
        owned = Ticket.objects.filter(ticket_type=ticket_type, holder_id=user.pk, status__in=HOLDING_STATUSES).count()
        if owned + quantity > limit:
            raise _error("Vous avez atteint le nombre de billets gratuits pour ce type.", 'ticket_limit_reached')
    elif TicketOrder.objects.filter(
            event=event, buyer_id=user.pk, status=TicketOrder.PENDING_PAYMENT, reserved_until__gt=now,
    ).count() >= config.max_pending_orders:
        raise _error("Terminez vos commandes en attente avant d'en créer une autre.", 'too_many_pending_orders')
    remaining = _remaining(ticket_type, now)
    if quantity > remaining:
        raise _error("Il ne reste pas assez de places.", 'sold_out', remaining=remaining)
    order = TicketOrder.objects.create(
        event=event, ticket_type=ticket_type, buyer_id=user.pk, quantity=quantity, unit_price=ticket_type.price,
        total_amount=ticket_type.price * quantity, currency=ticket_type.currency, idempotency_key=idempotency_key,
        reserved_until=now + timedelta(minutes=config.reservation_minutes),
    )
    if free:
        _issue(order)
    return order


def _pay(order, event, user, method, msisdn):
    result = payment_services.create_payment(
        idempotency_key=f'ticket:{order.id}', payer_user_id=user.pk, payer_context_type=CONTEXT_USER,
        payer_context_id=user.pk, purpose_type=PURPOSE_TICKET, purpose_id=order.id, item_amount=order.total_amount,
        currency=order.currency, method=method, msisdn=msisdn,
        # Reversement DIRECT à l'organisateur par le fournisseur : la plateforme ne détient jamais les fonds.
        beneficiary_type=event.organizer_context_type, beneficiary_id=event.organizer_context_id,
    )
    TicketOrder.objects.filter(pk=order.pk, payment_id__isnull=True).update(
        payment_id=result.payment_id, updated_at=timezone.now())


def _issue(order, payment_id=None):
    """Émet les billets (sous le verrou de l'événement). L'unicité (commande, rang) interdit tout doublon."""
    now = timezone.now()
    for sequence in range(order.quantity):
        Ticket.objects.create(
            order=order, sequence=sequence, event_id=order.event_id, ticket_type_id=order.ticket_type_id,
            holder_id=order.buyer_id)
    order.status, order.status_reason, order.fulfilled_at = TicketOrder.CONFIRMED, '', now
    order.payment_id = payment_id or order.payment_id
    order.save(update_fields=['status', 'status_reason', 'fulfilled_at', 'payment_id', 'updated_at'])
    event = order.event
    _audit(None, 'TICKETS_ISSUED', order, event, f'quantity={order.quantity}')


# --- Abonnés aux événements de paiement (idempotents, filtrent `purpose_type`) ------------------------------------

def _load_order(payload):
    order_id = parse_uuid(payload.get('purpose_id'))
    order = TicketOrder.objects.filter(pk=order_id).first() if order_id else None
    if order is None:
        raise PermanentEventError("commande inconnue")
    return order


def on_payment_succeeded(payload):
    if payload.get('purpose_type') != PURPOSE_TICKET:
        return
    order = _load_order(payload)
    payment = payment_services.get_payment(parse_uuid(payload.get('payment_id')))
    if (payment is None or payment.purpose_id != order.id or payment.item_amount != order.total_amount
            or payment.currency != order.currency
            or Decimal(str(payload.get('total_amount'))) != payment.total_amount):
        # Paiement réussi mais billet non émis (jamais de billet sur un montant discordant) : cas + remboursement à
        # approuver. On ne lève pas : l'exception annulerait ces écritures avec la transaction de l'abonné.
        return payment_services.flag_unserved(payment)
    with transaction.atomic():
        lock_row(Event, order.event_id)
        order = TicketOrder.objects.select_related('event', 'ticket_type').get(pk=order.pk)
        if order.fulfilled_at or order.refund_requested_at:
            return  # rejeu : aucun second effet
        now = timezone.now()
        reserved = order.status == TicketOrder.PENDING_PAYMENT and order.reserved_until > now
        refusal = None
        if order.event.status == Event.CANCELLED:
            refusal = 'event_cancelled'
        elif order.event.ends_at <= now:
            refusal = 'event_ended'
        elif not reserved and order.quantity > _remaining(order.ticket_type, now, exclude_order_id=order.pk):
            refusal = 'sold_out'  # confirmation tardive : la place a été revendue
        if refusal is None:
            _issue(order, payment_id=payment.id)
            return
        order.status, order.status_reason = TicketOrder.CANCELLED, refusal
        order.save(update_fields=['status', 'status_reason', 'updated_at'])
        _require_refund(order, refusal, payment_id=payment.id)
        _audit(None, 'TICKET_ORDER_REFUND_REQUIRED', order, order.event, f'reason={refusal}')


def on_payment_closed(payload):
    """Paiement échoué, expiré ou annulé : les places réservées sont libérées."""
    if payload.get('purpose_type') != PURPOSE_TICKET:
        return
    order = _load_order(payload)
    with transaction.atomic():
        lock_row(Event, order.event_id)
        TicketOrder.objects.filter(pk=order.pk, status=TicketOrder.PENDING_PAYMENT).update(
            status=TicketOrder.CANCELLED, status_reason='payment_closed', updated_at=timezone.now())


def on_refund_changed(payload):
    """Remboursement TOTAL confirmé : les billets non utilisés ne passent plus au contrôle."""
    if (payload.get('purpose_type') != PURPOSE_TICKET or payload.get('refund_status') != 'REFUNDED'
            or not payload.get('is_full')):
        return
    order = _load_order(payload)
    with transaction.atomic():
        lock_row(Event, order.event_id)
        now = timezone.now()
        invalidated = Ticket.objects.filter(order=order, status=Ticket.VALID).update(
            status=Ticket.CANCELLED, updated_at=now)
        TicketOrder.objects.filter(pk=order.pk, status=TicketOrder.CONFIRMED).update(
            status=TicketOrder.CANCELLED, status_reason='refunded', updated_at=now)
        if invalidated:
            _audit(None, 'TICKETS_INVALIDATED', order, order.event, f'reason=refunded; quantity={invalidated}')


def expire_orders(now=None) -> int:
    """Réservations échues : la commande expire et libère ses places (un paiement tardif recontrôle le quota)."""
    now = now or timezone.now()
    return TicketOrder.objects.filter(status=TicketOrder.PENDING_PAYMENT, reserved_until__lte=now).update(
        status=TicketOrder.EXPIRED, status_reason='reservation_elapsed', updated_at=now)


# --- Lecture du détenteur --------------------------------------------------------------------------------------

def orders_of(user_id):
    return (TicketOrder.objects.filter(buyer_id=user_id).select_related('event', 'ticket_type')
            .prefetch_related('tickets').order_by('-created_at', 'id'))


def tickets_of(user_id):
    return (Ticket.objects.filter(holder_id=user_id).select_related('event', 'ticket_type')
            .order_by('-created_at', 'order_id', 'sequence'))


def valid_tickets_for_pdf(user_id, *, ticket_id=None, order_id=None) -> list:
    """Billets `VALID` du compte à imprimer : un billet, ou tous ceux d'une commande. 404 pour tout autre compte,
    organisateur compris ; 409 si aucun billet n'est présentable."""
    if ticket_id is not None:
        tickets, missing = tickets_of(user_id).filter(pk=ticket_id), "Billet introuvable."
        known = tickets.exists()
    else:
        tickets, missing = tickets_of(user_id).filter(order_id=order_id), "Commande introuvable."
        known = orders_of(user_id).filter(pk=order_id).exists()
    if not known:
        raise NotFound(missing)
    valid = list(tickets.filter(status=Ticket.VALID, order__status=TicketOrder.CONFIRMED)
                 .select_related('event', 'ticket_type', 'order').order_by('sequence'))
    if not valid:
        raise _error("Aucun billet valide à télécharger.", 'no_valid_ticket')
    return valid


def holders_after_postponement(event_id) -> dict:
    """`{détenteur: il lui reste un billet valide}` (sinon, déjà scanné). Un billet annulé ou remboursé ne compte pas ;
    un billet scanné puis remboursé garde l'état `USED`, d'où le contrôle de la commande."""
    rows = (Ticket.objects.filter(event_id=event_id, status__in=HOLDING_STATUSES)
            .exclude(order__status_reason='refunded').values_list('holder_id'))
    return {holder: valid > 0 for holder, valid in rows.annotate(n=Count('id', filter=Q(status=Ticket.VALID)))}


def holders_after_cancellation(event_id) -> dict:
    """`{détenteur: un remboursement a été demandé pour lui}`. Seules comptent les commandes closes par l'annulation :
    une commande remboursée avant n'est plus concernée, un billet gratuit n'ouvre aucune demande."""
    rows = Ticket.objects.filter(event_id=event_id, order__status_reason='event_cancelled').values_list('holder_id')
    return {holder: asked is not None for holder, asked in rows.annotate(asked=Max('order__refund_requested_at'))}


# --- Contrôleurs désignés (ECA-06-S4) ------------------------------------------------------------------------------

def _require_organization(event):
    if event.organizer_context_type != CONTEXT_ORGANIZATION:
        raise _error("Seule une organisation peut désigner une équipe de contrôle.", 'event_staff_not_supported')


def _is_current(assignment, member) -> bool:
    """La désignation vaut pour l'appartenance EN COURS : après un départ, un retour dans l'équipe ne la ranime pas."""
    return member is not None and assignment.assigned_at >= member.joined_at


def _valid_staff(event) -> list:
    """`[(désignation, membre)]` valables à cet instant, les plus anciennes d'abord."""
    rows = list(event.staff.filter(status=EventStaffAssignment.ACTIVE).order_by('assigned_at', 'id'))
    members = {m.user_id: m for m in identity_services.get_active_members(
        event.organizer_context_id, user_ids=[row.user_id for row in rows])}
    return [(row, members[row.user_id]) for row in rows if _is_current(row, members.get(row.user_id))]


def _is_designated(event, user_id) -> bool:
    if event.organizer_context_type != CONTEXT_ORGANIZATION:
        return False
    row = event.staff.filter(user_id=user_id, status=EventStaffAssignment.ACTIVE).first()
    if row is None:
        return False
    members = identity_services.get_active_members(event.organizer_context_id, user_ids=[user_id])
    return _is_current(row, members[0] if members else None)


def list_staff(user, event_id) -> list:
    """Lire n'agit pas : permis même quand les changements d'équipe sont bloqués."""
    event, _ = get_managed_event(user, event_id, CAP_MANAGE_STAFF, ignore_restrictions=True)
    _require_organization(event)
    return _valid_staff(event)


def assign_staff(user, event_id, membership_id) -> tuple:
    """`(désignation, membre, créée)`. Déjà désigné : rien ne change, rien n'est journalisé, même au plafond."""
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_MANAGE_STAFF)
        _require_organization(event)
        if event.status == Event.CANCELLED or event.ends_at <= timezone.now():
            raise _error("Cet événement est annulé ou terminé : la désignation n'est plus possible.",
                         'event_not_editable')
        parsed = parse_uuid(membership_id)
        members = identity_services.get_active_members(
            event.organizer_context_id, membership_ids=[parsed]) if parsed else []
        if not members:
            # Réponse unique (inconnu, autre organisation, ancien membre, compte inactif) : n'apprend rien des comptes.
            raise _field_error('membership_id', "Ce membre ne peut pas être désigné.")
        member = members[0]
        assignment = event.staff.filter(user_id=member.user_id).first()
        if (assignment is not None and assignment.status == EventStaffAssignment.ACTIVE
                and _is_current(assignment, member)):
            return assignment, member, False
        limit = get_settings().max_staff_per_event
        if len(_valid_staff(event)) >= limit:
            raise _error("Le nombre maximal de contrôleurs désignés est atteint.", 'event_staff_limit_reached',
                         limit=limit)
        if assignment is None:
            assignment = EventStaffAssignment(event=event, user_id=member.user_id)
        assignment.status, assignment.assigned_at = EventStaffAssignment.ACTIVE, timezone.now()
        assignment.assigned_by_id, assignment.revoked_at, assignment.revoked_by_id = user.pk, None, None
        assignment.save()
        _audit(user, 'EVENT_STAFF_ASSIGNED', event, event, f'assignment={assignment.pk}; user={member.user_id}')
    return assignment, member, True


def revoke_staff(user, event_id, assignment_id) -> None:
    """Retirer un droit reste permis quand les changements d'équipe sont bloqués."""
    with transaction.atomic():
        event, _ = _locked_managed_event(user, event_id, CAP_MANAGE_STAFF, ignore_restrictions=True)
        _require_organization(event)
        assignment = event.staff.filter(pk=assignment_id).first()
        if assignment is None:
            raise NotFound("Désignation introuvable.")
        if assignment.status == EventStaffAssignment.REVOKED:
            return  # rejeu : sans effet
        assignment.status, assignment.revoked_at = EventStaffAssignment.REVOKED, timezone.now()
        assignment.revoked_by_id = user.pk
        assignment.save(update_fields=['status', 'revoked_at', 'revoked_by_id', 'updated_at'])
        _audit(user, 'EVENT_STAFF_REVOKED', event, event, f'assignment={assignment.pk}; user={assignment.user_id}')


def _staff_ended_after():
    """Un événement terminé avant cet instant n'est plus contrôlable par désignation (les rôles ne sont pas concernés)."""
    return timezone.now() - timedelta(hours=get_settings().check_in_listed_hours_after)


def my_check_ins(user):
    """Événements que ce compte contrôle par désignation : à venir, en cours, ou terminés depuis peu (même délai que le
    contrôle lui-même)."""
    since = identity_services.get_member_since_by_organization(user.pk, CAP_CHECK_IN)
    if not since:
        return Event.objects.none()
    current = Q()
    for organization_id, joined_at in since.items():
        current |= Q(organizer_context_id=organization_id, staff__assigned_at__gte=joined_at)
    # Un seul `filter()` : les conditions sur `staff__` portent sur la même désignation.
    return live_events().filter(
        current, organizer_context_type=CONTEXT_ORGANIZATION, staff__user_id=user.pk,
        staff__status=EventStaffAssignment.ACTIVE, status__in=Event.ON_SALE_STATUSES, ends_at__gt=_staff_ended_after(),
    ).order_by('starts_at', 'id')


# --- Contrôle des entrées ----------------------------------------------------------------------------------------

def authorize_check_in(user, event_id) -> tuple:
    """`(événement, 'role' | 'staff')` : SEUL point de passage du contrôle des entrées (ADR 0006 §22.3).

    La désignation ne remplace que le rôle. `DENY_PERMISSION` est le seul refus qu'elle lève : `authorize_on` ne le rend
    qu'après l'appartenance active, l'état de l'organisation et l'état du compte. Elle s'éteint après la fin de
    l'événement, au bout du délai réglé ; le droit tiré d'un rôle, non.

    Périmètres `CITY` et `UNIT` (inactifs en V1) : `authorize_on` rend aussi `DENY_PERMISSION` quand le périmètre ne
    couvre pas l'événement, et la désignation lèverait ce refus. À trancher avant de les activer (ADR 0006 §22.7)."""
    event = live_events().filter(pk=event_id).first()
    if event is None:
        raise NotFound("Événement introuvable.")
    organizer = (event.organizer_context_type, event.organizer_context_id)
    try:
        identity_services.authorize_on(user, *organizer, CAP_CHECK_IN)
    except ContextDenied as exc:
        if exc.get_codes() == DENY_RELATION:
            raise NotFound("Événement introuvable.") from None
        if exc.get_codes() != DENY_PERMISSION:
            raise
        if _is_designated(event, user.pk) and event.ends_at > _staff_ended_after():
            return event, VIA_STAFF
        # Qui voit l'événement apprend que son rôle ne suffit pas ; les autres n'apprennent rien.
        if identity_services.can(user.pk, *organizer, CAP_VIEW):
            raise
        raise NotFound("Événement introuvable.") from None
    return event, VIA_ROLE


def check_in_opens_at(event, config):
    return event.starts_at - timedelta(hours=config.check_in_opens_hours_before)


def check_in_info(user, event_id) -> tuple:
    """`(événement, ouverture du contrôle, entrées)` : ni billets émis, ni recettes, ni détenteur."""
    event, _ = authorize_check_in(user, event_id)
    entered = Ticket.objects.filter(event=event, status=Ticket.USED).count()
    return event, check_in_opens_at(event, get_settings()), entered


def check_in(user, event_id, token) -> Ticket:
    """Valide une entrée. Compare-and-set `VALID -> USED` : deux scans simultanés ne donnent qu'une entrée."""
    event, _ = authorize_check_in(user, event_id)
    ticket_id = tokens.read_token(token, event.pk)
    ticket = Ticket.objects.filter(pk=ticket_id, event=event).first() if ticket_id else None
    if ticket is None:
        raise _error("Billet non reconnu pour cet événement.", 'ticket_invalid', 400)
    opens_at = check_in_opens_at(event, get_settings())
    if ticket.status == Ticket.VALID and timezone.now() < opens_at:
        # Avant l'ouverture : refusé SANS consommer le billet (un scan prématuré ne doit pas le brûler).
        raise _error("Le contrôle des entrées n'est pas encore ouvert pour cet événement.", 'check_in_not_open',
                     opens_at=opens_at.isoformat())
    with transaction.atomic():
        now = timezone.now()
        accepted = Ticket.objects.filter(pk=ticket.pk, status=Ticket.VALID).update(
            status=Ticket.USED, checked_in_at=now, checked_in_by_id=user.pk, updated_at=now)
        _, via = authorize_check_in(user, event_id)  # révocation survenue entre-temps : tout est annulé
        ticket = Ticket.objects.select_related('ticket_type').get(pk=ticket.pk)
        _audit(user, 'TICKET_CHECKED_IN' if accepted else 'TICKET_SCAN_REFUSED', ticket, event,
               f'status={ticket.status}; via={via}')
    if accepted:
        return ticket
    extra = {'ticket_code': ticket.code, 'ticket_type': ticket.ticket_type.name}
    if ticket.status == Ticket.USED:
        first = timezone.localtime(ticket.checked_in_at)
        raise _error(f"Billet déjà utilisé : premier scan le {first:%d/%m/%Y à %H:%M}.", 'ticket_already_used',
                     first_scanned_at=first.isoformat(), **extra)
    raise _error("Ce billet est annulé.", 'ticket_cancelled', **extra)


def verify_ticket(user, event_id, token) -> dict:
    """Vérifie l'authenticité d'un billet SANS le consommer (lecture seule sur Ticket).

    Accepte le jeton du QR ou le code court imprimé (`TKT-XXXXXXXX`). Billet falsifié, d'un autre événement ou
    inconnu : réponse unique `not_recognized` (pas d'oracle). Aucune donnée personnelle dans la réponse."""
    event, via = authorize_check_in(user, event_id)
    limit = get_settings().verify_per_hour_per_account
    since = timezone.now() - timedelta(hours=1)
    count, oldest = moderation_audit_window(user.pk, 'TICKET_VERIFIED', since)
    # Course connue et acceptée : deux requêtes simultanées peuvent dépasser le quota de quelques unités
    # (compteur lu puis écrit sans verrou) ; le quota est un frein anti-abus, pas une garantie stricte.
    if count >= limit:
        if not moderation_audit_window(user.pk, 'TICKET_VERIFY_THROTTLED', since)[0]:
            record_audit(user, 'TICKET_VERIFY_THROTTLED', target=event, details=f'limit={limit}',
                         context=(event.organizer_context_type, event.organizer_context_id))
        wait = max(1, int((oldest + timedelta(hours=1) - timezone.now()).total_seconds()) + 1)
        raise Throttled(wait=wait)
    ticket = None
    if isinstance(token, str) and len(token) <= tokens.MAX_TOKEN_LENGTH:
        cleaned = token.strip()
        if cleaned.startswith(tokens.PREFIX + '.'):
            ticket_id = tokens.read_token(cleaned, event.pk)
            ticket = Ticket.objects.filter(pk=ticket_id, event=event).select_related('ticket_type').first() \
                if ticket_id else None
        elif _SHORT_CODE.match(cleaned.upper()):
            ticket = Ticket.objects.filter(code=cleaned.upper(), event=event).select_related('ticket_type').first()
    result = {'status': 'not_recognized'}
    if ticket is not None:
        info = {'ticket_type': ticket.ticket_type.name, 'event': event.title, 'event_status': event.status}
        if ticket.status == Ticket.VALID:
            result = {'status': 'authentic', **info}
        elif ticket.status == Ticket.USED:
            result = {'status': 'used', **info,
                      'checked_in_at': timezone.localtime(ticket.checked_in_at).isoformat()}
        elif ticket.status == Ticket.CANCELLED:
            result = {'status': 'cancelled', **info}
    # Trace sans jeton ni condensé de la saisie : le résultat et la longueur seulement.
    length = len(token) if isinstance(token, str) else 0
    record_audit(user, 'TICKET_VERIFIED', target=event,
                 details=f'result={result["status"]}; input_length={length}; via={via}',
                 context=(event.organizer_context_type, event.organizer_context_id))
    return result


# --- Registre d'obligations de fermeture d'organisation (ADR 0011 §6.4) -------------------------------------------

def open_closure_obligations(context_type, context_id) -> list:
    """Codes seulement, lecture seule : `tickets_sold` tant qu'un billet valide existe pour un événement de ce
    contexte qui n'est ni annulé ni terminé (le détenteur y a droit)."""
    held = Ticket.objects.filter(
        status=Ticket.VALID, event__organizer_context_type=context_type, event__organizer_context_id=context_id,
        event__ends_at__gte=timezone.now(),
    ).exclude(event__status=Event.CANCELLED)
    return ['tickets_sold'] if held.exists() else []


# --- Accueil public agrégé (PERF-1b) -------------------------------------------------------------------------

def public_home_events(request, limit: int) -> list:
    """Prochains événements publics (même filtre et même tri que `GET events/?when=upcoming`), cartes par lot."""
    from .serializers import EventPresenter

    # Catégorie jointe : l'accueil tient son budget de requêtes (apps/home/tests_perf.py)
    upcoming = public_queryset().select_related('category').filter(ends_at__gt=timezone.now())
    events = list(upcoming.order_by('starts_at', 'id')[:limit])
    presenter = EventPresenter(request, events)
    return [presenter.card(event) for event in events]

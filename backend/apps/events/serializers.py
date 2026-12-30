"""Entrées (validation DRF) et représentations JSON (dictionnaires explicites : rien d'autre ne sort)."""
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from django.utils.functional import cached_property
from rest_framework import serializers

from apps.catalog import services as catalog_services
from apps.common.image_uploads import validate_uploaded_image
from apps.identity import services as identity_services
from apps.payments import services as payment_services
from apps.payments.serializers import payment_dict

from . import services, tokens
from .models import EventCategory, Ticket, TicketType


class EventInput(serializers.Serializer):
    title = serializers.CharField(min_length=5, max_length=150)
    description = serializers.CharField(min_length=10, max_length=5000)
    category_id = serializers.UUIDField(required=False, allow_null=True)
    city_id = serializers.UUIDField()
    commune_id = serializers.UUIDField(required=False, allow_null=True)
    venue_name = serializers.CharField(max_length=150)
    address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    image = serializers.ImageField(required=False, allow_null=True, validators=[validate_uploaded_image])


class PostponeInput(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()


class CancelInput(serializers.Serializer):
    message = serializers.CharField(max_length=500, required=False, allow_blank=True)


class TicketTypeInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    description = serializers.CharField(max_length=255, required=False, allow_blank=True)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0'))
    currency = serializers.ChoiceField(choices=('USD', 'CDF'))
    quota = serializers.IntegerField(min_value=0, max_value=1_000_000)
    max_per_order = serializers.IntegerField(min_value=1, required=False)
    sales_start = serializers.DateTimeField(required=False, allow_null=True)
    sales_end = serializers.DateTimeField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)


class OrderInput(serializers.Serializer):
    ticket_type_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=100)


def iso(value):
    return serializers.DateTimeField().to_representation(value) if value else None


def category_dict(category):
    return {'id': str(category.pk), 'name': category.name, 'slug': category.slug}


def _absolute(request, path):
    return request.build_absolute_uri(path) if path else None


def _is_open(event):
    """L'événement peut encore vendre : en ligne et non terminé."""
    return event.deleted_at is None and event.status in event.ON_SALE_STATUSES and event.ends_at > timezone.now()


class EventPresenter:
    """Prépare en lot les référentiels, organisateurs et compteurs d'une page d'événements (pas de N+1 externe)."""

    def __init__(self, request, events):
        events = list(events)
        self.request = request
        self.cities = catalog_services.get_cities_by_ids([e.city_id for e in events])
        self.communes = catalog_services.get_communes_by_ids([e.commune_id for e in events if e.commune_id])
        self.categories = {e.category_id: e.category for e in events if type(e).category.is_cached(e) and e.category_id}
        self.categories.update(EventCategory.objects.in_bulk(
            {e.category_id for e in events if e.category_id and e.category_id not in self.categories}))
        self.organizers = identity_services.get_seller_summaries(
            [(e.organizer_context_type, e.organizer_context_id) for e in events])
        self.types = {e.pk: [] for e in events}
        for ticket_type in TicketType.objects.filter(event_id__in=list(self.types)).order_by('price', 'created_at', 'id'):
            self.types[ticket_type.event_id].append(ticket_type)
        self.committed = services.committed_by_type([t.pk for rows in self.types.values() for t in rows])

    @cached_property
    def _ticketing_switched_off(self):
        """Lu une fois par page, et seulement pour les fiches : les cartes n'en dépendent pas."""
        return services.ticketing_switched_off()

    def _remaining(self, ticket_type):
        return max(ticket_type.quota - sum(self.committed[ticket_type.pk]), 0)

    def card(self, event):
        city, commune = self.cities.get(event.city_id), self.communes.get(event.commune_id)
        category = self.categories.get(event.category_id)
        organizer = self.organizers.get((event.organizer_context_type, event.organizer_context_id))
        active = [t for t in self.types[event.pk] if t.is_active]
        lowest = {}
        for ticket_type in active:
            if ticket_type.price > 0:
                lowest.setdefault(ticket_type.currency, ticket_type.price)  # déjà triés par prix
        return {
            'id': str(event.pk), 'title': event.title, 'status': event.status,
            'category': category_dict(category) if category else None,
            'starts_at': iso(event.starts_at), 'ends_at': iso(event.ends_at),
            'city': {'id': str(city.id), 'name': city.name} if city else None,
            'commune': {'id': str(commune.id), 'name': commune.name} if commune else None,
            'venue_name': event.venue_name,
            'image': _absolute(self.request, event.image.url if event.image else None),
            'organizer': {
                'type': event.organizer_context_type, 'id': str(event.organizer_context_id),
                'display_name': organizer.display_name if organizer else None,
                'photo': _absolute(self.request, organizer.photo) if organizer else None,
            },
            'is_free': not lowest,
            'price_from': [{'currency': c, 'amount': str(a)} for c, a in sorted(lowest.items())],
            'sold_out': bool(active) and all(self._remaining(t) == 0 for t in active),
        }

    def ticket_type(self, event, ticket_type, config, managed=False):
        remaining = self._remaining(ticket_type)
        data = {
            'id': str(ticket_type.pk), 'name': ticket_type.name, 'description': ticket_type.description,
            'price': str(ticket_type.price), 'currency': ticket_type.currency, 'is_free': ticket_type.price == 0,
            'remaining': remaining, 'sold_out': remaining == 0,
            # Public : la quantité que l'achat acceptera ; organisateur : le plafond qu'il a réglé.
            'max_per_order': ticket_type.max_per_order if managed else services.order_limit(ticket_type, config),
            'sales_start': iso(ticket_type.sales_start), 'sales_end': iso(ticket_type.sales_end),
            'on_sale': _is_open(event) and services.is_on_sale(ticket_type),
        }
        if managed:
            sold, held = self.committed[ticket_type.pk]
            data.update(quota=ticket_type.quota, sold=sold, held=held, is_active=ticket_type.is_active)
        return data

    def detail(self, event, managed=False):
        config = services.get_settings()
        types = [t for t in self.types[event.pk] if managed or t.is_active]
        data = {
            **self.card(event), 'description': event.description, 'address': event.address,
            'previous_starts_at': iso(event.previous_starts_at),
            'cancellation_message': event.cancellation_message,
            'ticketing_available': (config.ticketing_enabled and _is_open(event)
                                    and not self._ticketing_switched_off),
            'ticket_types': [self.ticket_type(event, t, config, managed) for t in types],
        }
        if managed:
            purge_at = event.deleted_at and event.deleted_at + timedelta(days=config.trash_retention_days)
            data.update(published_at=iso(event.published_at), cancelled_at=iso(event.cancelled_at),
                        deleted_at=iso(event.deleted_at), purge_at=iso(purge_at),
                        # Plafond qu'aura un type créé sans `max_per_order` (`services.create_ticket_type`).
                        default_max_per_order=config.effective_default_max_per_order)
        return data


def event_brief(event):
    return {
        'id': str(event.pk), 'title': event.title, 'status': event.status, 'starts_at': iso(event.starts_at),
        'ends_at': iso(event.ends_at), 'venue_name': event.venue_name,
    }


def staff_dict(assignment, member):
    return {
        'id': str(assignment.pk), 'membership_id': str(member.membership_id), 'display_name': member.display_name,
        'role': member.role, 'joined_at': iso(member.joined_at), 'assigned_at': iso(assignment.assigned_at),
    }


def check_in_info_dict(event, opens_at, checked_in):
    return {'event': event_brief(event), 'check_in_opens_at': iso(opens_at), 'checked_in': checked_in}


def my_check_in_dicts(events):
    """Page de « Mes contrôles » : noms des organisations et ouverture du contrôle lus une fois."""
    config = services.get_settings()
    names = identity_services.get_context_names(
        [(e.organizer_context_type, e.organizer_context_id) for e in events])
    return [{
        'event': event_brief(event),
        'organizer': {
            'id': str(event.organizer_context_id),
            'display_name': names.get((event.organizer_context_type, event.organizer_context_id)),
        },
        'check_in_opens_at': iso(services.check_in_opens_at(event, config)),
    } for event in events]


def ticket_dict(ticket, event=None, ticket_type=None):
    event, ticket_type = event or ticket.event, ticket_type or ticket.ticket_type
    return {
        'id': str(ticket.pk), 'code': ticket.code, 'status': ticket.status, 'event': event_brief(event),
        'ticket_type': {'id': str(ticket_type.pk), 'name': ticket_type.name},
        'qr_token': None if ticket.status == Ticket.CANCELLED else tokens.build_token(ticket.pk, event.pk),
        'issued_at': iso(ticket.created_at), 'checked_in_at': iso(ticket.checked_in_at),
    }


def order_dict(order, payments=None):
    payment = None
    if order.payment_id:
        payment = (payments or {}).get(order.payment_id) or payment_services.get_payment(order.payment_id)
    return {
        'id': str(order.pk), 'status': order.status, 'status_reason': order.status_reason,
        'refund_requested': order.refund_requested_at is not None, 'event': event_brief(order.event),
        'ticket_type': {'id': str(order.ticket_type_id), 'name': order.ticket_type.name},
        'quantity': order.quantity, 'unit_price': str(order.unit_price), 'total_amount': str(order.total_amount),
        'currency': order.currency, 'reserved_until': iso(order.reserved_until), 'created_at': iso(order.created_at),
        'payment': payment_dict(payment) if payment else None,
        'tickets': [ticket_dict(t, order.event, order.ticket_type)
                    for t in sorted(order.tickets.all(), key=lambda t: t.sequence)],
    }

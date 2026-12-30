"""Vues des événements : fines, tout le métier est dans `services.py`. Aucune route ne marque un billet « payé »."""
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import permissions
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.payments import services as payment_services
from apps.payments.api_helpers import PurchaseThrottle, idempotency_key, no_store, ok, payment_input, replayed

from . import ics, pdf, services
from .serializers import (
    CancelInput, EventInput, EventPresenter, OrderInput, PostponeInput, TicketTypeInput, category_dict,
    check_in_info_dict, my_check_in_dicts, order_dict, staff_dict, ticket_dict,
)


def _validated(serializer_class, data, partial=False):
    serializer = serializer_class(data=data, partial=partial)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def _page(view, queryset, render):
    """Page standard `{count, next, previous, results}` ; `render(objets)` produit les dictionnaires par lot."""
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, view.request, view=view)
    return paginator.get_paginated_response(render(page))


def _cards(request):
    def render(events):
        presenter = EventPresenter(request, events)
        return [presenter.card(event) for event in events]
    return render


def _apply_filters(queryset, params):
    if params.get('commune'):
        commune = parse_uuid(params['commune'])
        queryset = queryset.filter(commune_id=commune) if commune else queryset.none()
    if params.get('category'):
        queryset = queryset.filter(category_id=services.resolve_category(params['category']))
    free = params.get('free')
    if free:
        if free not in ('true', 'false'):
            raise CodedAPIException({'free': ["Valeurs admises : true, false."]}, 'invalid', 400)
        queryset = services.filter_free(queryset, free == 'true')
    return queryset


class _PublicView(APIView):
    acting_context_exempt = "lecture publique, indépendante du demandeur"
    authentication_classes = []  # un jeton périmé ne casse pas la page publique
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']


class EventListView(_PublicView):
    def get(self, request):
        params = request.query_params
        queryset = services.public_queryset()
        if params.get('city'):
            queryset = queryset.filter(city_id=services.resolve_city(params['city']))
        when = params.get('when', 'upcoming')
        if when not in ('upcoming', 'past'):
            raise CodedAPIException({'when': ["Valeurs admises : upcoming, past."]}, 'invalid', 400)
        if params.get('month'):
            start, end = services.month_bounds(services.parse_month(params['month']))
            queryset = queryset.filter(starts_at__lt=end, ends_at__gt=start).order_by('starts_at', 'id')
        elif when == 'past':
            queryset = queryset.filter(ends_at__lte=timezone.now()).order_by('-starts_at', 'id')
        else:
            queryset = queryset.filter(ends_at__gt=timezone.now()).order_by('starts_at', 'id')
        if params.get('organization'):
            organization = parse_uuid(params['organization'])
            if organization is None:
                raise CodedAPIException({'organization': ["Identifiant invalide."]}, 'invalid', 400)
            queryset = queryset.filter(organizer_context_type=CONTEXT_ORGANIZATION, organizer_context_id=organization)
        organizer_type, organizer_id = params.get('organizer_type'), params.get('organizer_id')
        if organizer_type or organizer_id:
            parsed = parse_uuid(organizer_id)
            queryset = (queryset.filter(organizer_context_type=organizer_type, organizer_context_id=parsed)
                        if parsed else queryset.none())
        return _page(self, _apply_filters(queryset, params), _cards(request))


class CategoryListView(_PublicView):
    def get(self, request):
        return _page(self, services.active_categories(), lambda rows: [
            {**category_dict(category), 'description': category.description} for category in rows])


class CalendarView(_PublicView):
    def get(self, request):
        params = request.query_params
        city_id = services.resolve_city(params.get('city'))
        month = services.parse_month(params.get('month'))
        start, end = services.month_bounds(month)
        queryset = services.public_queryset().filter(city_id=city_id, starts_at__lt=end, ends_at__gt=start)
        if params.get('organization'):
            organization = parse_uuid(params['organization'])
            if organization is None:
                raise CodedAPIException({'organization': ["Identifiant invalide."]}, 'invalid', 400)
            queryset = queryset.filter(organizer_context_type=CONTEXT_ORGANIZATION, organizer_context_id=organization)
        events = list(_apply_filters(queryset, params).order_by('starts_at', 'id')[:services.CALENDAR_LIMIT])
        presenter = EventPresenter(request, events)
        cards = {event.pk: presenter.card(event) for event in events}
        city = services.catalog_services.get_cities_by_ids([city_id])[city_id]
        return Response({
            'city': {'id': str(city.id), 'name': city.name}, 'month': f'{month:%Y-%m}',
            'timezone': timezone.get_current_timezone_name(), 'count': len(events),
            'days': [{'date': day.isoformat(), 'events': [cards[e.pk] for e in rows]}
                     for day, rows in services.calendar_days(events, month)],
        })


class EventDetailView(_PublicView):
    def get(self, request, pk):
        event = services.get_public_event(pk)
        return Response(EventPresenter(request, [event]).detail(event))


class EventCalendarFileView(_PublicView):
    def get(self, request, pk):
        event = services.get_public_event(pk)
        card = EventPresenter(request, [event]).card(event)
        location = ', '.join(part for part in (
            event.venue_name, event.address, (card['commune'] or {}).get('name'), (card['city'] or {}).get('name'),
        ) if part)
        response = HttpResponse(ics.build_calendar(event, location=location), content_type='text/calendar; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="evenement-{event.pk}.ics"'
        return response


# --- Achat et billets du compte --------------------------------------------------------------------------------

class _PersonalView(APIView):
    acting_context_exempt = "billets toujours personnels : le compte connecté, jamais un contexte d'organisation"
    permission_classes = [permissions.IsAuthenticated]


class OrderCreateView(_PersonalView):
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return [*super().get_throttles(), PurchaseThrottle()]

    def post(self, request, pk):
        key = idempotency_key(request)
        data = request.data if isinstance(request.data, dict) else {}
        if 'amount' in data or 'total_amount' in data or 'price' in data:
            raise CodedAPIException("Le montant n'est pas accepté : il est fixé par le serveur.",
                                    'amount_not_accepted', 400)
        values = _validated(OrderInput, data)
        method, msisdn = None, ''
        if not services.is_free_type(pk, values['ticket_type_id']):
            method, msisdn = payment_input(data)
        result = services.create_order(
            user=request.user, event_id=pk, ticket_type_id=values['ticket_type_id'], quantity=values['quantity'],
            idempotency_key=key, method=method, msisdn=msisdn,
        )
        order = services.orders_of(request.user.pk).get(pk=result.order.pk)
        return replayed(ok(order_dict(order), status=201 if result.created else 200), result.created)


class OrderListView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        def render(orders):
            payments = payment_services.get_payments_by_ids([o.payment_id for o in orders if o.payment_id])
            return [order_dict(order, payments) for order in orders]
        return no_store(_page(self, services.orders_of(request.user.pk), render))


class OrderDetailView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        order = services.orders_of(request.user.pk).filter(pk=pk).first()
        if order is None:
            raise NotFound("Commande introuvable.")
        return ok(order_dict(order))


class TicketListView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        queryset = services.tickets_of(request.user.pk)
        if request.query_params.get('event'):
            event_id = parse_uuid(request.query_params['event'])
            queryset = queryset.filter(event_id=event_id) if event_id else queryset.none()
        if request.query_params.get('status'):
            queryset = queryset.filter(status=request.query_params['status'])
        return no_store(_page(self, queryset, lambda rows: [ticket_dict(t) for t in rows]))


class TicketDetailView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        ticket = services.tickets_of(request.user.pk).filter(pk=pk).first()
        if ticket is None:
            raise NotFound("Billet introuvable.")
        return ok(ticket_dict(ticket))


class TicketPdfThrottle(UserRateThrottle):
    """Le tracé des QR coûte du processeur : plafond par compte, commun aux deux routes."""
    scope = 'ticket_pdf'
    rate = '60/hour'


class _PdfView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get_throttles(self):
        return [*super().get_throttles(), TicketPdfThrottle()]

    @staticmethod
    def pdf_response(tickets, filename):
        response = no_store(HttpResponse(pdf.build_tickets_pdf(tickets), content_type='application/pdf'))
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class TicketPdfView(_PdfView):
    def get(self, request, pk):
        tickets = services.valid_tickets_for_pdf(request.user.pk, ticket_id=pk)
        return self.pdf_response(tickets, f'billet-{tickets[0].code}.pdf')


class OrderPdfView(_PdfView):
    def get(self, request, pk):
        tickets = services.valid_tickets_for_pdf(request.user.pk, order_id=pk)
        return self.pdf_response(tickets, f'billets-{str(pk)[:8]}.pdf')


# --- Organisateur ------------------------------------------------------------------------------------------------

def _managed(request, event, status=200):
    try:
        event.refresh_from_db()  # valeurs enregistrées, telles que la base les rend
    except event.DoesNotExist:  # supprimé définitivement depuis la fin de la transaction
        raise NotFound("Événement introuvable.") from None
    return ok(EventPresenter(request, [event]).detail(event, managed=True), status=status)


class _ObjectView(APIView):
    acting_context_exempt = "autorisé d'après le contexte détenteur de l'événement, jamais d'après l'en-tête"
    permission_classes = [permissions.IsAuthenticated]


def _managed_page(view, trashed=False):
    ctx = services.ensure_organizer_context(view.acting_context)
    identity_services.authorize(ctx, services.CAP_VIEW)
    queryset = services.managed_events(ctx, trashed)
    if view.request.query_params.get('status'):
        queryset = queryset.filter(status=view.request.query_params['status'])

    def render(events):
        presenter = EventPresenter(view.request, events)
        return [presenter.detail(event, managed=True) for event in events]
    return no_store(_page(view, queryset, render))


class ManageListCreateView(identity_services.ActingContextMixin, APIView):
    """`X-Context` : organisation ou prestataire pour le compte duquel on liste et on crée."""

    def get(self, request):
        return _managed_page(self)

    def post(self, request):
        ctx = services.ensure_organizer_context(self.acting_context)
        event = services.create_event(request.user, ctx, _validated(EventInput, request.data))
        return _managed(request, event, status=201)


class TrashListView(identity_services.ActingContextMixin, APIView):
    """`X-Context` : corbeille de l'organisation ou du prestataire."""
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        return _managed_page(self, trashed=True)


class ManageDetailView(_ObjectView):
    http_method_names = ['get', 'patch', 'head', 'options']

    def get(self, request, pk):
        event, _ = services.get_managed_event(request.user, pk, services.CAP_VIEW)
        return _managed(request, event)

    def patch(self, request, pk):
        services.get_managed_event(request.user, pk, services.CAP_EDIT)
        return _managed(request, services.update_event(request.user, pk, _validated(EventInput, request.data, True)))


class PublishView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        return _managed(request, services.publish(request.user, pk))


class PostponeView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        services.get_managed_event(request.user, pk, services.CAP_EDIT)
        values = _validated(PostponeInput, request.data)
        return _managed(request, services.postpone(request.user, pk, values['starts_at'], values['ends_at']))


class CancelView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        services.get_managed_event(request.user, pk, services.CAP_CANCEL)
        values = _validated(CancelInput, request.data)
        return _managed(request, services.cancel(request.user, pk, values.get('message', '')))


class TrashView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        return _managed(request, services.move_to_trash(request.user, pk))


class RestoreView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        return _managed(request, services.restore_from_trash(request.user, pk))


class DeleteView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        data = request.data if isinstance(request.data, dict) else {}
        services.delete_permanently(request.user, pk, confirmed=data.get('confirm'))
        return no_store(Response(status=204))


class TicketTypeCreateView(_ObjectView):
    parser_classes = [JSONParser]  # en multipart, DRF lirait `is_active` absent comme faux
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        event, _ = services.get_managed_event(request.user, pk, services.CAP_EDIT)
        services.create_ticket_type(request.user, pk, _validated(TicketTypeInput, request.data))
        return _managed(request, event, status=201)


class TicketTypeUpdateView(_ObjectView):
    parser_classes = [JSONParser]  # en multipart, DRF lirait `is_active` absent comme faux
    http_method_names = ['patch', 'options']

    def patch(self, request, pk, type_id):
        event, _ = services.get_managed_event(request.user, pk, services.CAP_EDIT)
        services.update_ticket_type(request.user, pk, type_id, _validated(TicketTypeInput, request.data, True))
        return _managed(request, event)


class StaffListView(_ObjectView):
    http_method_names = ['get', 'post', 'head', 'options']

    def get(self, request, pk):
        rows = services.list_staff(request.user, pk)
        return no_store(_page(self, rows, lambda page: [staff_dict(*row) for row in page]))

    def post(self, request, pk):
        data = request.data if isinstance(request.data, dict) else {}
        assignment, member, created = services.assign_staff(request.user, pk, data.get('membership_id'))
        return ok(staff_dict(assignment, member), status=201 if created else 200)


class StaffDetailView(_ObjectView):
    http_method_names = ['delete', 'options']

    def delete(self, request, pk, assignment_id):
        services.revoke_staff(request.user, pk, assignment_id)
        return no_store(Response(status=204))


class MyCheckInListView(APIView):
    acting_context_exempt = "désignations toujours personnelles : le compte connecté, jamais l'en-tête"
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        return no_store(_page(self, services.my_check_ins(request.user), my_check_in_dicts))


class CheckInView(_ObjectView):
    http_method_names = ['get', 'post', 'head', 'options']

    def get(self, request, pk):
        return ok(check_in_info_dict(*services.check_in_info(request.user, pk)))

    def post(self, request, pk):
        data = request.data if isinstance(request.data, dict) else {}
        ticket = services.check_in(request.user, pk, data.get('token'))
        return ok({'result': 'accepted', 'ticket': {
            'code': ticket.code, 'ticket_type': ticket.ticket_type.name, 'status': ticket.status,
            'checked_in_at': timezone.localtime(ticket.checked_in_at).isoformat(),
        }})


class VerifyTicketView(_ObjectView):
    """Authenticité d'un billet sans le consommer (distinct du check-in)."""
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        data = request.data if isinstance(request.data, dict) else {}
        return ok(services.verify_ticket(request.user, pk, data.get('token')))


class SummaryView(_ObjectView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        return ok(services.summary(request.user, pk))

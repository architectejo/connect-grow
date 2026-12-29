"""DEMO-D : événements, calendrier par ville, billetterie QR et contrôle des entrées."""
import io
import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.forms.models import model_to_dict
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.catalog.models import City
from apps.common.testing_clock import OrderedClockMixin
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.payments import services as payment_services
from apps.payments import states
from apps.payments.models import FakeProviderEntry, Payment, ProviderEvent, ReconciliationCase, Refund
from apps.payments.providers.base import ProviderTimeout
from apps.payments.providers.fake import FakeProvider, build_event_body
from apps.payments.tests_support import PaymentsBase, ctx_header, fake_provider, msisdn
from apps.platform_core import services as platform_services
from apps.platform_core.models import OutboxDelivery
from apps.platform_core.testing import dispatch_outbox_now

from . import services, subscribers, tokens
from .models import Event, EventCategory, EventsSettings, Ticket, TicketOrder, TicketType


@fake_provider
class EventsBase(OrderedClockMixin, PaymentsBase):
    def setUp(self):
        super().setUp()
        payment_services.set_purpose_enabled('ticket', True)
        self.fan = self.user('fan@example.com', 'Fan Zorglub')
        self.fan2 = self.user('fan2@example.com', 'Deuxième')
        self.analyst = self.member('ANALYST')
        self.editor = self.member('EDITOR')
        self.anon = APIClient()

    def user(self, email, name):
        from apps.identity.models import User
        return User.objects.create_user(email=email, password='x', full_name=name)

    # --- fabriques (par l'API) ------------------------------------------------------------------------------
    def default_category(self):
        """Obligatoire pour publier. Créée à la demande : sans événement, la liste des catégories reste vide."""
        return EventCategory.objects.get_or_create(slug='categorie-de-test', defaults={'name': 'Catégorie de test'})[0]

    def organizer(self, user=None):
        return self.client_for(user or self.owner), ctx_header('ORGANIZATION', self.org.pk)

    def event_data(self, **overrides):
        start = timezone.now() + timedelta(days=10)
        if 'category_id' not in overrides:
            overrides['category_id'] = str(self.default_category().pk)
        return {
            'title': 'Concert de démonstration', 'description': 'Une soirée fictive de démonstration.',
            'city_id': str(self.city.id), 'commune_id': str(self.commune.id), 'venue_name': 'Salle Exemple',
            'starts_at': start.isoformat(), 'ends_at': (start + timedelta(hours=3)).isoformat(), **overrides,
        }

    def create_event(self, published=True, **overrides):
        client, header = self.organizer()
        response = client.post(reverse('events-manage'), self.event_data(**overrides), format='json', **header)
        self.assertEqual(response.status_code, 201, response.content)
        event = Event.objects.get(pk=response.json()['id'])
        if published:
            response = client.post(reverse('events-publish', args=[event.pk]))
            self.assertEqual(response.status_code, 200, response.content)
            event.refresh_from_db()
        return event

    def add_type(self, event, price='10.00', quota=100, currency='USD', **extra):
        client, _ = self.organizer()
        body = {'name': 'Standard', 'price': price, 'currency': currency, 'quota': quota, **extra}
        response = client.post(reverse('events-ticket-types', args=[event.pk]), body, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return TicketType.objects.filter(event=event).order_by('-created_at').first()

    def buy(self, ticket_type, user=None, quantity=1, last4='0001', key=None, **extra):
        body = {'ticket_type_id': str(ticket_type.pk), 'quantity': quantity, **extra}
        if ticket_type.price > 0:
            body['payment'] = {'method': 'MPESA', 'msisdn': msisdn(last4)}
        return self.client_for(user or self.fan).post(
            reverse('events-order-create', args=[ticket_type.event_id]), body, format='json',
            HTTP_IDEMPOTENCY_KEY=key or self.key())

    def paid_ticket(self, ticket_type, user=None, quantity=1):
        response = self.buy(ticket_type, user=user, quantity=quantity)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        return TicketOrder.objects.get(pk=response.json()['id'])

    def scan(self, event, token, user=None):
        return self.client_for(user or self.owner).post(
            reverse('events-check-in', args=[event.pk]), {'token': token}, format='json')

    def token(self, ticket):
        return tokens.build_token(ticket.pk, ticket.event_id)


class PublishingTests(EventsBase):
    def test_draft_is_private_then_published(self):
        event = self.create_event(published=False)
        self.assertEqual(self.anon.get(reverse('events-detail', args=[event.pk])).status_code, 404)
        self.assertEqual(self.anon.get(reverse('events-list')).json()['count'], 0)
        client, _ = self.organizer(self.editor)
        self.assertEqual(client.post(reverse('events-publish', args=[event.pk])).status_code, 200)
        body = self.anon.get(reverse('events-list')).json()
        self.assertEqual((body['count'], body['results'][0]['title']), (1, event.title))
        self.assertTrue(AuditLog.objects.filter(action='EVENT_PUBLISHED', actor=self.editor).exists())

    def test_rights(self):
        client, header = self.organizer(self.analyst)
        self.assertEqual(client.post(reverse('events-manage'), self.event_data(), format='json', **header).status_code, 403)
        personal = self.client_for(self.owner).post(reverse('events-manage'), self.event_data(), format='json')
        self.assertEqual(personal.json()['code'], 'organizer_context_required')
        event = self.create_event()
        stranger = self.client_for(self.fan)
        for name in ('events-manage-detail', 'events-summary'):
            self.assertEqual(stranger.get(reverse(name, args=[event.pk])).status_code, 404, name)
        self.assertEqual(stranger.post(reverse('events-cancel', args=[event.pk])).status_code, 404)
        self.assertEqual(client.post(reverse('events-cancel', args=[event.pk])).status_code, 403)
        self.assertEqual(self.anon.post(reverse('events-cancel', args=[event.pk])).status_code, 401)

    def test_provider_can_organize(self):
        from apps.identity.models import ProviderProfile
        profile = ProviderProfile.objects.create(user=self.fan, display_name='Fan Services', bio='Atelier')
        client, header = self.client_for(self.fan), ctx_header('PROVIDER', profile.pk)
        response = client.post(reverse('events-manage'), self.event_data(), format='json', **header)
        self.assertEqual(response.status_code, 201, response.content)
        published = client.post(reverse('events-publish', args=[response.json()['id']]))
        self.assertEqual(published.json()['organizer']['type'], 'PROVIDER', published.content)
        self.assertEqual(client.get(reverse('events-manage'), **header).json()['count'], 1)

    def test_image_upload_is_reencoded(self):
        from apps.common.factories import make_test_image
        client, header = self.organizer()
        data = self.event_data(image=make_test_image())
        response = client.post(reverse('events-manage'), data, format='multipart', **header)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(response.json()['image'].endswith('.webp'))

    def test_invalid_dates_and_commune(self):
        client, header = self.organizer()
        past = (timezone.now() - timedelta(days=1)).isoformat()
        response = client.post(reverse('events-manage'), self.event_data(starts_at=past), format='json', **header)
        self.assertIn('starts_at', response.json())
        other = City.objects.create(name='Matadi')
        response = client.post(reverse('events-manage'), self.event_data(city_id=str(other.id)), format='json', **header)
        self.assertIn('commune_id', response.json())

    def test_suspended_organizer_events_are_hidden(self):
        from apps.identity.testing import make_suspended
        event = self.create_event()
        make_suspended(self.org)
        self.assertEqual(self.anon.get(reverse('events-list')).json()['count'], 0)
        self.assertEqual(self.anon.get(reverse('events-detail', args=[event.pk])).status_code, 404)

    def test_calendar_by_city_and_month_and_ics(self):
        start = (timezone.localtime() + timedelta(days=40)).replace(day=10, hour=18, minute=0, second=0, microsecond=0)
        event = self.create_event(
            starts_at=start.isoformat(), ends_at=(start + timedelta(days=1)).isoformat(),
            title='Salon, édition; spéciale')
        month = f'{start:%Y-%m}'
        body = self.anon.get(reverse('events-calendar'), {'city': self.city.slug, 'month': month}).json()
        self.assertEqual(body['count'], 1)
        self.assertEqual([d['date'][-2:] for d in body['days']], ['10', '11'])
        other = City.objects.create(name='Matadi')
        self.assertEqual(self.anon.get(reverse('events-calendar'), {'city': str(other.id), 'month': month}).json()['count'], 0)
        self.assertEqual(self.anon.get(reverse('events-calendar'), {'city': self.city.slug, 'month': '2026-13'}).status_code, 400)
        self.assertEqual(self.anon.get(reverse('events-calendar')).status_code, 400)
        response = self.anon.get(reverse('events-ics', args=[event.pk]))
        self.assertEqual(response['Content-Type'], 'text/calendar; charset=utf-8')
        text = response.content.decode()
        self.assertIn('BEGIN:VEVENT\r\n', text)
        self.assertIn('SUMMARY:Salon\\, édition\\; spéciale', text)
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split('\r\n')))

    def test_free_filter(self):
        free = self.create_event(title='Entrée libre démo')
        paid = self.create_event(title='Soirée payante démo')
        self.add_type(paid)
        ids = lambda value: [r['id'] for r in self.anon.get(reverse('events-list'), {'free': value}).json()['results']]
        self.assertEqual((ids('true'), ids('false')), ([str(free.pk)], [str(paid.pk)]))

    def test_after_publication_dates_change_only_by_postponing(self):
        event = self.create_event()
        kind = self.add_type(event)
        order = self.paid_ticket(kind)
        client, _ = self.organizer()
        later = (event.starts_at + timedelta(days=5)).isoformat()
        self.assertEqual(client.patch(reverse('events-manage-detail', args=[event.pk]), {'starts_at': later},
                                      format='json').status_code, 400)
        response = client.post(reverse('events-postpone', args=[event.pk]), {
            'starts_at': later, 'ends_at': (event.ends_at + timedelta(days=5)).isoformat()}, format='json')
        self.assertEqual((response.status_code, response.json()['status']), (200, 'POSTPONED'), response.content)
        self.assertIsNotNone(response.json()['previous_starts_at'])
        dispatch_outbox_now()
        self.assertEqual(order.tickets.get().status, Ticket.VALID)
        self.assertEqual(Notification.objects.filter(user=self.fan, title='Événement reporté').count(), 1)


class DefaultMaxPerOrderTests(EventsBase):
    """ECA-17 : plafond de billets par commande d'un nouveau type, réglé dans le back-office (règle 11)."""

    def setUp(self):
        super().setUp()
        self.event = self.create_event()

    def configure(self, **values):
        EventsSettings.objects.update_or_create(pk=EventsSettings.SINGLETON_ID, defaults=values)

    def post_type(self, **extra):
        client, _ = self.organizer()
        body = {'name': 'Standard', 'price': '0', 'currency': 'USD', 'quota': 50, **extra}
        return client.post(reverse('events-ticket-types', args=[self.event.pk]), body, format='json')

    def cap(self, name, **extra):
        """Plafond d'un type créé par l'API, relu par son nom (deux créations peuvent avoir le même horodatage)."""
        self.assertEqual(self.post_type(name=name, **extra).status_code, 201)
        return TicketType.objects.get(event=self.event, name=name).max_per_order

    def test_default_is_five_then_follows_the_setting_without_touching_existing_types(self):
        first = self.add_type(self.event, price='0')
        self.assertEqual(first.max_per_order, 5)
        self.configure(default_max_per_order=3)
        self.assertEqual(self.cap('Second'), 3)
        first.refresh_from_db()
        self.assertEqual(first.max_per_order, 5)
        self.assertEqual(self.buy(first, quantity=5).status_code, 201)

    def test_default_applies_to_the_purchase_limit(self):
        self.configure(default_max_per_order=2)
        kind = self.add_type(self.event, price='0')
        self.assertEqual(self.buy(kind, quantity=3).status_code, 400)
        self.assertEqual(self.buy(kind, quantity=2).status_code, 201)

    def test_default_above_the_maximum_is_capped(self):
        self.configure(default_max_per_order=8, max_tickets_per_order=4)
        self.assertEqual(self.cap('Plafonné'), 4)

    def test_explicit_value_wins_over_the_default_and_stays_under_the_maximum(self):
        self.configure(default_max_per_order=2)
        self.assertEqual(self.cap('Choisi', max_per_order=7), 7)
        self.assertEqual(self.cap('Limite', max_per_order=10), 10)
        refused = self.post_type(name='Trop', max_per_order=11)
        self.assertEqual(refused.status_code, 400)
        self.assertIn('max_per_order', refused.json())
        self.assertEqual(TicketType.objects.count(), 2)

    def test_model_default_follows_the_same_rule(self):
        self.configure(default_max_per_order=8, max_tickets_per_order=6)
        values = {'event': self.event, 'price': 0, 'currency': 'USD', 'quota': 1}
        self.assertEqual(TicketType.objects.create(name='A', **values).max_per_order, 6)
        self.assertEqual(TicketType.objects.create(name='B', max_per_order=9, **values).max_per_order, 9)

    def test_back_office_change_is_validated_and_audited(self):
        from apps.identity.models import User
        staff = User.objects.create_superuser(email='admin@example.com', password='x', full_name='Admin')
        self.client.force_login(staff)
        row = EventsSettings.get_solo()
        url = reverse('admin:events_eventssettings_change', args=[row.pk])
        self.assertContains(self.client.get(url), 'name="default_max_per_order"')
        for bad in (0, 101):
            response = self.client.post(url, {**model_to_dict(row), 'default_max_per_order': bad})
            self.assertEqual(response.status_code, 200)  # formulaire réaffiché avec son erreur
            self.assertIn('default_max_per_order', response.context['adminform'].form.errors)
        self.assertEqual(EventsSettings.get_solo().default_max_per_order, 5)
        response = self.client.post(url, {**model_to_dict(row), 'default_max_per_order': 20})  # > maximum : accepté
        self.assertEqual(response.status_code, 302)
        entry = AuditLog.objects.get(action='SETTINGS_CHANGED', actor=staff)
        self.assertIn('default_max_per_order : 5 -> 20', entry.details)
        self.assertEqual(self.cap('Plafonné'), 10)


class LoweredMaximumTests(EventsBase):
    """Maximum par commande abaissé dans le back-office sous le plafond (5) d'un type déjà créé."""

    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.kind = self.add_type(self.event, price='0', quota=50, max_per_order=5)
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.SINGLETON_ID, defaults={'max_tickets_per_order': 3})

    def patch_type(self, **body):
        client, _ = self.organizer()
        url = reverse('events-ticket-type-detail', args=[self.event.pk, self.kind.pk])
        response = client.patch(url, body, format='json')
        self.kind.refresh_from_db()
        return response

    def test_unrelated_change_is_accepted(self):
        response = self.patch_type(is_active=False)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((self.kind.is_active, self.kind.max_per_order), (False, 5))

    def test_full_form_with_the_unchanged_cap_is_accepted(self):
        response = self.patch_type(  # corps envoyé par le formulaire : tous les champs, plafond actuel compris
            name='Renommé', description='', price='0.00', currency='USD', quota=40, max_per_order=5)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((self.kind.name, self.kind.quota, self.kind.max_per_order), ('Renommé', 40, 5))

    def test_new_cap_above_the_maximum_is_still_refused(self):
        for value in (4, 6):
            response = self.patch_type(max_per_order=value)
            self.assertEqual((response.status_code, list(response.json())), (400, ['max_per_order']), response.content)
            self.assertEqual(self.kind.max_per_order, 5)
        self.assertEqual(self.patch_type(max_per_order=3).status_code, 200)
        self.assertEqual(self.kind.max_per_order, 3)

    def test_sales_dates_are_still_checked(self):
        start = timezone.now() + timedelta(days=2)
        self.assertEqual(self.patch_type(sales_start=start.isoformat()).status_code, 200)
        response = self.patch_type(sales_end=(start - timedelta(hours=1)).isoformat())
        self.assertEqual((response.status_code, list(response.json())), (400, ['sales_end']), response.content)
        self.assertIsNone(self.kind.sales_end)

    def test_purchase_applies_the_lowest_of_the_two_caps(self):
        self.assertEqual(self.buy(self.kind, quantity=4).status_code, 400)
        self.assertEqual(self.buy(self.kind, quantity=3).status_code, 201)
        self.assertEqual(self.patch_type(max_per_order=2).status_code, 200)
        self.assertEqual(self.buy(self.kind, user=self.fan2, quantity=3).status_code, 400)
        self.assertEqual(self.buy(self.kind, user=self.fan2, quantity=2).status_code, 201)


class PurchaseTests(EventsBase):
    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.kind = self.add_type(self.event, price='10.00', quota=5)

    def test_no_ticket_before_the_signed_webhook(self):
        response = self.buy(self.kind, quantity=2)
        body = response.json()
        self.assertEqual((response.status_code, body['status'], body['tickets']), (201, 'PENDING_PAYMENT', []))
        payment = Payment.objects.get()
        # Montant exact, aucune commission ni frais plateforme ; bénéficiaire = l'organisateur (reversement direct).
        self.assertEqual((payment.total_amount, payment.provider_fee, payment.currency), (Decimal('20.00'), 0, 'USD'))
        self.assertEqual((payment.beneficiary_type, payment.beneficiary_id), ('ORGANIZATION', self.org.pk))
        dispatch_outbox_now()
        self.assertEqual(Ticket.objects.count(), 0)
        self.deliver_all()
        self.assertEqual(Ticket.objects.count(), 2)
        body = self.client_for(self.fan).get(reverse('events-order-detail', args=[body['id']])).json()
        self.assertEqual((body['status'], body['payment']['status'], len(body['tickets'])), ('CONFIRMED', 'SUCCESSFUL', 2))

    def test_invalid_signature_issues_nothing(self):
        self.buy(self.kind)
        payment = Payment.objects.get()
        for kwargs in ({'secret': 'mauvais'}, {'signed': False}):
            self.assertEqual(self.webhook(self.event_body(payment), **kwargs).status_code, 401)
        dispatch_outbox_now()
        self.assertEqual((Ticket.objects.count(), TicketOrder.objects.get().status), (0, 'PENDING_PAYMENT'))

    def test_duplicate_webhook_and_replayed_event_issue_once(self):
        self.buy(self.kind, quantity=2, last4='0005')  # envoyé deux fois par le faux fournisseur
        self.deliver_all()
        entry = FakeProviderEntry.objects.get()
        self.assertEqual(self.webhook(build_event_body(entry)).json()['status'], 'duplicate')
        from apps.platform_core.models import OutboxEvent
        services.on_payment_succeeded(OutboxEvent.objects.get(event_type='payments.payment_succeeded').payload)
        dispatch_outbox_now()
        self.assertEqual((Ticket.objects.count(), ProviderEvent.objects.count()), (2, 1))

    def test_failure_releases_the_seats(self):
        self.buy(self.kind, quantity=5, last4='0002')
        self.deliver_all()
        order = TicketOrder.objects.get()
        self.assertEqual((order.status, order.status_reason), ('CANCELLED', 'payment_closed'))
        self.assertEqual(self.buy(self.kind, user=self.fan2, quantity=5).status_code, 201)

    def test_expiry_releases_the_seats(self):
        self.buy(self.kind, quantity=5, last4='0003')
        self.assertEqual(self.buy(self.kind, user=self.fan2).json()['code'], 'sold_out')
        TicketOrder.objects.update(reserved_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(services.expire_orders(), 1)
        Payment.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        payment_services.expire_due_payments()
        dispatch_outbox_now()
        self.assertEqual((Payment.objects.get().status, Ticket.objects.count()), ('EXPIRED', 0))
        self.assertEqual(self.buy(self.kind, user=self.fan2, quantity=5).status_code, 201)

    def test_network_cut_then_retry_never_charges_twice(self):
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout('coupure')):
            first = self.buy(self.kind, key='cle-coupure-0001')
        self.assertEqual((first.status_code, first.json()['payment']['status']), (201, 'INITIATED'))
        second = self.buy(self.kind, key='cle-coupure-0001')
        third = self.buy(self.kind, key='cle-coupure-0001')
        self.assertEqual((second.status_code, third.status_code), (200, 200))
        self.assertEqual(second['Idempotent-Replayed'], 'true')
        self.assertEqual((TicketOrder.objects.count(), Payment.objects.count(),
                          FakeProviderEntry.objects.count()), (1, 1, 1))
        self.deliver_all()
        self.assertEqual(Ticket.objects.count(), 1)
        conflict = self.buy(self.kind, quantity=2, key='cle-coupure-0001')
        self.assertEqual(conflict.json()['code'], 'idempotency_conflict')

    def test_amount_mismatch_issues_nothing(self):
        self.buy(self.kind, last4='0007')
        self.deliver_all()
        self.assertEqual((Payment.objects.get().status, Ticket.objects.count()), ('RECONCILIATION_REQUIRED', 0))

    def test_missing_webhook_is_caught_up_by_reconciliation(self):
        self.buy(self.kind, last4='0006')
        self.deliver_all()
        self.assertEqual(Ticket.objects.count(), 0)
        payment_services.reconcile()
        dispatch_outbox_now()
        self.assertEqual(Ticket.objects.count(), 1)

    def test_no_oversale_including_pending_reservations(self):
        self.assertEqual(self.buy(self.kind, quantity=4).status_code, 201)
        response = self.buy(self.kind, user=self.fan2, quantity=2)
        self.assertEqual((response.status_code, response.json()['code'], response.json()['remaining']), (409, 'sold_out', 1))
        self.assertEqual(self.buy(self.kind, user=self.fan2, quantity=1).status_code, 201)
        self.deliver_all()
        self.assertEqual(Ticket.objects.count(), 5)
        self.assertEqual(self.buy(self.kind, user=self.fan2).json()['code'], 'sold_out')
        self.assertTrue(self.anon.get(reverse('events-detail', args=[self.event.pk])).json()['sold_out'])

    def test_late_success_after_resale_issues_nothing_and_requests_a_refund(self):
        self.buy(self.kind, quantity=5, last4='0004')  # confirmation différée
        TicketOrder.objects.update(reserved_until=timezone.now() - timedelta(minutes=1))
        late = TicketOrder.objects.get()
        self.assertEqual(self.buy(self.kind, user=self.fan2, quantity=5).status_code, 201)
        self.deliver_all()  # livre les deux confirmations
        late.refresh_from_db()
        self.assertEqual(Ticket.objects.count(), 5)
        self.assertEqual((late.status, late.status_reason, late.tickets.count()), ('CANCELLED', 'sold_out', 0))
        dispatch_outbox_now()
        refund = Refund.objects.get()
        self.assertEqual((refund.status, refund.amount, refund.payment.status), ('REQUESTED', Decimal('50.00'), 'SUCCESSFUL'))

    def test_client_cannot_set_the_price_or_declare_success(self):
        response = self.buy(self.kind, amount='0.01')
        self.assertEqual(response.json()['code'], 'amount_not_accepted')
        no_key = self.client_for(self.fan).post(
            reverse('events-order-create', args=[self.event.pk]),
            {'ticket_type_id': str(self.kind.pk), 'quantity': 1}, format='json')
        self.assertEqual(no_key.json()['code'], 'idempotency_key_required')
        self.assertEqual(self.anon.post(reverse('events-order-create', args=[self.event.pk]), {}).status_code, 401)

    def test_other_provider_without_direct_payout_is_refused_without_reservation(self):
        with mock.patch.object(FakeProvider, 'supports_merchant_payout', False):
            response = self.buy(self.kind)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'payments_disabled'))
        self.assertEqual((TicketOrder.objects.count(), Payment.objects.count()), (0, 0))

    def test_switches(self):
        payment_services.set_purpose_enabled('ticket', False)
        self.assertEqual(self.buy(self.kind).json()['code'], 'payments_disabled')
        EventsSettings.objects.update_or_create(pk=EventsSettings.SINGLETON_ID, defaults={'ticketing_enabled': False})
        self.assertEqual(self.buy(self.kind).json()['code'], 'ticketing_disabled')

    def test_free_ticket_is_issued_directly_without_payment(self):
        free = self.add_type(self.event, price='0', quota=3, max_per_order=2)
        response = self.buy(free, quantity=2)
        self.assertEqual((response.status_code, response.json()['status'], len(response.json()['tickets'])),
                         (201, 'CONFIRMED', 2), response.content)
        self.assertIsNone(response.json()['payment'])
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(self.buy(free).json()['code'], 'ticket_limit_reached')
        self.assertEqual(self.buy(free, user=self.fan2, quantity=2).json()['code'], 'sold_out')

    def test_sales_window_and_ticket_type_protection(self):
        client, _ = self.organizer()
        url = reverse('events-ticket-type-detail', args=[self.event.pk, self.kind.pk])
        self.buy(self.kind, quantity=2)
        self.assertEqual(client.patch(url, {'price': '1.00'}, format='json').json()['code'], 'ticket_type_locked')
        self.assertEqual(client.patch(url, {'quota': 1}, format='json').json()['code'], 'quota_below_committed')
        self.assertEqual(client.patch(url, {'is_active': False}, format='json').status_code, 200)
        self.assertEqual(self.buy(self.kind, user=self.fan2).json()['code'], 'sales_closed')

    def test_orders_and_tickets_are_private(self):
        order = self.paid_ticket(self.kind)
        ticket = order.tickets.get()
        other = self.client_for(self.fan2)
        self.assertEqual(other.get(reverse('events-order-detail', args=[order.pk])).status_code, 404)
        self.assertEqual(other.get(reverse('events-ticket-detail', args=[ticket.pk])).status_code, 404)
        self.assertEqual(other.get(reverse('events-tickets')).json()['count'], 0)
        self.assertEqual(self.client_for(self.fan).get(reverse('events-tickets')).json()['count'], 1)


class CheckInTests(EventsBase):
    def setUp(self):
        super().setUp()
        start = timezone.now() + timedelta(hours=2)  # fenêtre d'ouverture des scans atteinte (12 h par défaut)
        self.event = self.create_event(starts_at=start.isoformat(), ends_at=(start + timedelta(hours=3)).isoformat())
        self.kind = self.add_type(self.event)
        self.order = self.paid_ticket(self.kind)
        self.ticket = self.order.tickets.get()

    def test_token_is_signed_and_carries_no_personal_data(self):
        body = self.client_for(self.fan).get(reverse('events-ticket-detail', args=[self.ticket.pk])).json()
        token = body['qr_token']
        prefix, identifier, signature = token.split('.')
        self.assertEqual((prefix, identifier, len(signature)), ('CPT1', self.ticket.pk.hex, 32))
        for secret in ('Zorglub', 'fan@example.com', self.fan.pk.hex, str(self.fan.pk)):
            self.assertNotIn(secret, token)
        forged = f'CPT1.{identifier}.{"A" * 32}'
        for bad in (forged, token[:-1], 'CPT1..', 'é.é.é', '', None, 12):
            self.assertEqual(self.scan(self.event, bad).json()['code'], 'ticket_invalid', bad)
        with self.settings(EVENTS_TICKET_SECRET='une-autre-cle'):
            self.assertEqual(self.scan(self.event, token).json()['code'], 'ticket_invalid')
        other = self.create_event(title='Autre soirée démo')
        self.assertEqual(self.scan(other, token).json()['code'], 'ticket_invalid')

    def test_second_scan_is_refused_with_the_first_time(self):
        first = self.scan(self.event, self.token(self.ticket), user=self.editor)
        self.assertEqual((first.status_code, first.json()['result']), (200, 'accepted'), first.content)
        second = self.scan(self.event, self.token(self.ticket))
        self.assertEqual((second.status_code, second.json()['code']), (409, 'ticket_already_used'))
        self.assertEqual(second.json()['first_scanned_at'], first.json()['ticket']['checked_in_at'])
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.checked_in_by_id, self.editor.pk)
        self.assertEqual(AuditLog.objects.filter(action='TICKET_CHECKED_IN').count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='TICKET_SCAN_REFUSED').count(), 1)
        summary = self.client_for(self.owner).get(reverse('events-summary', args=[self.event.pk])).json()
        self.assertEqual(summary['totals'], {'issued': 1, 'checked_in': 1, 'attendance_rate': 1.0})
        self.assertEqual(summary['revenue'], [{'currency': 'USD', 'amount': '10.00'}])
        self.assertIsNone(self.client_for(self.editor).get(
            reverse('events-summary', args=[self.event.pk])).json()['revenue'])

    def test_scan_before_the_opening_window_is_refused_and_does_not_consume_the_ticket(self):
        early = timezone.now() + timedelta(days=3)
        event = self.create_event(title='Soirée lointaine', starts_at=early.isoformat(),
                                  ends_at=(early + timedelta(hours=3)).isoformat())
        order = self.paid_ticket(self.add_type(event))
        ticket = order.tickets.get()
        refused = self.scan(event, self.token(ticket))
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'check_in_not_open'))
        ticket.refresh_from_db()
        self.assertEqual((ticket.status, ticket.checked_in_at), (Ticket.VALID, None))  # billet intact
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.SINGLETON_ID, defaults={'check_in_opens_hours_before': 72})  # réglable : la fenêtre s'ouvre
        self.assertEqual(self.scan(event, self.token(ticket)).json()['result'], 'accepted')

    def test_check_in_is_reserved_to_the_team(self):
        token = self.token(self.ticket)
        self.assertEqual(self.scan(self.event, token, user=self.fan).status_code, 404)
        self.assertEqual(self.scan(self.event, token, user=self.analyst).status_code, 403)
        self.assertEqual(APIClient().post(reverse('events-check-in', args=[self.event.pk])).status_code, 401)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.VALID)

    # --- Vérification d'authenticité (REM-2), sans consommer le billet ---

    def verify(self, event, token, user=None):
        return self.client_for(user or self.owner).post(
            reverse('events-verify-ticket', args=[event.pk]), {'token': token}, format='json')

    def test_verify_authentic_does_not_write_the_ticket(self):
        before = Ticket.objects.filter(pk=self.ticket.pk).values().get()
        response = self.verify(self.event, self.token(self.ticket), user=self.editor)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {'status': 'authentic', 'ticket_type': self.kind.name,
                                           'event': self.event.title, 'event_status': self.event.status})
        Event.objects.filter(pk=self.event.pk).update(status=Event.CANCELLED)
        self.assertEqual(self.verify(self.event, self.token(self.ticket)).json()['event_status'], 'CANCELLED')
        Event.objects.filter(pk=self.event.pk).update(status=self.event.status)
        self.assertEqual(Ticket.objects.filter(pk=self.ticket.pk).values().get(), before)
        self.assertEqual(self.scan(self.event, self.token(self.ticket)).json()['result'], 'accepted')

    def test_verify_manual_short_code(self):
        self.assertEqual(self.verify(self.event, self.ticket.code.lower()).json()['status'], 'authentic')

    def test_verify_used_and_cancelled(self):
        self.scan(self.event, self.token(self.ticket))
        used = self.verify(self.event, self.token(self.ticket)).json()
        self.assertEqual(used['status'], 'used')
        self.assertIn('checked_in_at', used)
        Ticket.objects.filter(pk=self.ticket.pk).update(status=Ticket.CANCELLED)
        self.assertEqual(self.verify(self.event, self.token(self.ticket)).json()['status'], 'cancelled')

    def test_verify_not_recognized_is_identical_for_every_failure(self):
        other = self.create_event(title='Autre soirée démo')
        good = self.token(self.ticket)
        forged = f'CPT1.{self.ticket.pk.hex}.{"A" * 32}'
        unknown = tokens.build_token(Ticket().pk, self.event.pk)
        bodies = {self.verify(self.event, t).content for t in (forged, unknown, 'n-importe-quoi', '', None, 12, 'TKT-ZZZZZZZZ')}
        bodies.add(self.verify(other, good).content)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(json.loads(bodies.pop()), {'status': 'not_recognized'})

    def test_verify_is_reserved_to_the_team(self):
        token = self.token(self.ticket)
        self.assertEqual(self.verify(self.event, token, user=self.fan).status_code, 404)
        self.assertEqual(APIClient().post(reverse('events-verify-ticket', args=[self.event.pk])).status_code, 401)

    def test_verify_is_audited_without_the_full_token(self):
        token = self.token(self.ticket)
        self.verify(self.event, token)
        entry = AuditLog.objects.get(action='TICKET_VERIFIED')
        self.assertEqual(entry.actor_id, self.owner.pk)
        self.assertEqual(entry.target_id, self.event.pk)
        self.assertIn('authentic', entry.details)
        self.assertNotIn(token, entry.details)
        self.assertNotIn(token.split('.')[2], entry.details)
        self.assertNotIn('ref=', entry.details)
        self.assertIn(f'input_length={len(token)}', entry.details)

    def test_verify_quota_is_configurable_and_returns_429(self):
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.SINGLETON_ID, defaults={'verify_per_hour_per_account': 2})
        token = self.token(self.ticket)
        self.assertEqual(self.verify(self.event, token).status_code, 200)
        self.assertEqual(self.verify(self.event, token).status_code, 200)
        refused = self.verify(self.event, token)
        self.assertEqual(refused.status_code, 429)
        self.assertTrue(int(refused['Retry-After']) >= 1)
        self.assertEqual(self.verify(self.event, token).status_code, 429)
        self.assertEqual(AuditLog.objects.filter(action='TICKET_VERIFY_THROTTLED').count(), 1)  # une fois par fenêtre
        self.assertEqual(self.verify(self.event, token, user=self.editor).status_code, 200)  # par compte

    def test_full_refund_invalidates_the_ticket(self):
        staff = self.user('finance@example.com', 'Finance')
        staff.is_superuser = staff.is_staff = True
        staff.save()
        payment = Payment.objects.get()
        with self.settings(PAYMENTS_DEMO_STAFF_BYPASS=True):
            refund = payment_services.open_refund_request(payment.pk, reason_code='test', idempotency_key='r-test-0001')
            payment_services.approve_refund(refund.pk, staff)
        self.deliver_all()
        self.assertEqual(self.scan(self.event, self.token(self.ticket)).json()['code'], 'ticket_cancelled')


class CancellationTests(EventsBase):
    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.kind = self.add_type(self.event, quota=10)
        self.free = self.add_type(self.event, price='0', quota=10)

    def cancel(self):
        client, _ = self.organizer()
        response = client.post(reverse('events-cancel', args=[self.event.pk]), {'message': 'Salle indisponible.'},
                               format='json')
        self.assertEqual((response.status_code, response.json()['status']), (200, 'CANCELLED'), response.content)
        dispatch_outbox_now()

    def test_cancellation_invalidates_tickets_and_opens_refund_requests_only(self):
        order = self.paid_ticket(self.kind, quantity=2)
        self.assertEqual(self.buy(self.free, user=self.fan2).status_code, 201)
        self.cancel()
        self.cancel()  # rejeu sans effet
        self.assertEqual(set(Ticket.objects.values_list('status', flat=True)), {'CANCELLED'})
        refund = Refund.objects.get()  # une seule demande, aucune pour le billet gratuit
        self.assertEqual((refund.status, refund.amount, refund.currency, refund.source),
                         (states.R_REQUESTED, Decimal('20.00'), 'USD', 'MODULE'))
        payment = Payment.objects.get()
        self.assertEqual(payment.status, states.SUCCESSFUL)  # le paiement d'origine n'est jamais réécrit
        self.assertFalse(FakeProviderEntry.objects.filter(kind='REFUND').exists())  # rien envoyé au fournisseur
        payment_services.poll_refunds()
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_REQUESTED)
        order.refresh_from_db()
        self.assertEqual((order.status, order.status_reason, order.refund_requested_at is not None),
                         ('CANCELLED', 'event_cancelled', True))
        ticket = order.tickets.first()
        self.assertEqual(self.scan(self.event, self.token(ticket)).json()['code'], 'ticket_cancelled')
        self.assertIsNone(self.client_for(self.fan).get(
            reverse('events-ticket-detail', args=[ticket.pk])).json()['qr_token'])
        self.assertEqual(Notification.objects.filter(user=self.fan, title='Événement annulé').count(), 1)
        self.assertTrue(AuditLog.objects.filter(action='EVENT_CANCELLED', actor=self.owner).exists())
        self.assertEqual(self.anon.get(reverse('events-list')).json()['count'], 0)
        self.assertEqual(self.anon.get(reverse('events-detail', args=[self.event.pk])).json()['status'], 'CANCELLED')
        self.assertEqual(self.buy(self.kind).json()['code'], 'event_not_on_sale')

    def test_an_editor_cannot_cancel_an_event_with_sold_tickets_but_an_admin_can(self):
        self.paid_ticket(self.kind)
        url = reverse('events-cancel', args=[self.event.pk])
        denied = self.client_for(self.editor).post(url, {'message': 'x'}, format='json')
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'DENY_PERMISSION'))
        self.event.refresh_from_db()
        self.assertNotEqual(self.event.status, 'CANCELLED')
        self.assertEqual(Ticket.objects.filter(status='CANCELLED').count(), 0)
        ok = self.client_for(self.member('ADMIN')).post(url, {'message': 'x'}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)

    def test_a_free_ticket_also_keeps_cancellation_from_editors(self):
        self.assertEqual(self.buy(self.event.ticket_types.get(price=0)).status_code, 201)
        denied = self.client_for(self.editor).post(
            reverse('events-cancel', args=[self.event.pk]), {'message': 'x'}, format='json')
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'DENY_PERMISSION'))
        self.assertIn('dont des billets ont été émis', denied.content.decode())

    def test_an_editor_can_still_cancel_an_event_without_sold_tickets(self):
        response = self.client_for(self.editor).post(
            reverse('events-cancel', args=[self.event.pk]), {'message': 'x'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)

    def test_ticket_is_issued_when_the_provider_fee_is_passed_through(self):
        """item_amount <-> commande ; total_amount (avec frais) <-> charge utile : jamais de faux « montant discordant »."""
        response = self.buy(self.kind, last4='0004')
        self.assertEqual(response.status_code, 201, response.content)
        payment = Payment.objects.get()
        Payment.objects.filter(pk=payment.pk).update(
            provider_fee=Decimal('0.50'), total_amount=payment.item_amount + Decimal('0.50'))
        payment.refresh_from_db()
        services.on_payment_succeeded({
            'purpose_type': 'ticket', 'purpose_id': str(payment.purpose_id), 'payment_id': str(payment.id),
            'total_amount': str(payment.total_amount), 'transition_id': str(payment.id)})
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertEqual(ReconciliationCase.objects.count(), 0)

    def test_payment_confirmed_after_cancellation_gives_no_ticket(self):
        self.buy(self.kind, last4='0004')
        self.cancel()
        self.assertEqual(Refund.objects.count(), 0)  # rien n'est encore payé
        self.deliver_all()
        dispatch_outbox_now()
        self.assertEqual(Ticket.objects.count(), 0)
        self.assertEqual(Refund.objects.get().status, states.R_REQUESTED)


class HolderNoticeTests(EventsBase):
    """Texte de l'avis d'annulation ou de report : vrai pour ce que le détenteur possède réellement."""

    CANCELLED = "L'événement « Concert de démonstration » est annulé. Votre billet n'est plus valable."
    CANCELLED_WITH_REFUND = CANCELLED + (
        " Une demande de remboursement a été ouverte pour la somme payée et pas encore remboursée ; elle doit encore "
        "être traitée.")

    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.add_type(self.event, price='10.00', quota=10)
        self.add_type(self.event, price='0', quota=10, name='Gratuit')
        self.paid, self.free = (self.event.ticket_types.get(price=price) for price in (10, 0))

    def refunded_ticket(self, scanned=False):
        order = self.paid_ticket(self.paid)
        if scanned:
            order.tickets.update(status=Ticket.USED)
        services.on_refund_changed({
            'purpose_type': 'ticket', 'purpose_id': str(order.pk), 'refund_status': 'REFUNDED', 'is_full': True})
        order.refresh_from_db()
        self.assertEqual((order.status, order.status_reason), ('CANCELLED', 'refunded'))

    def free_ticket(self, user=None):
        self.assertEqual(self.buy(self.free, user=user).status_code, 201)

    def cancel(self):
        services.cancel(self.owner, self.event.pk)
        dispatch_outbox_now()

    def postpone(self):
        """Reporte l'événement et rend le début attendu de l'avis."""
        later = self.event.starts_at + timedelta(days=5)
        services.postpone(self.owner, self.event.pk, later, later + timedelta(hours=3))
        dispatch_outbox_now()
        return f"L'événement « Concert de démonstration » est reporté au {timezone.localtime(later):%d/%m/%Y à %H:%M}."

    def notices(self, user=None):
        return list(Notification.objects.filter(
            user=user or self.fan, link=f'/events/{self.event.pk}').values_list('content', flat=True))

    def test_postponement_is_not_announced_to_a_refunded_buyer(self):
        self.refunded_ticket()
        self.free_ticket(self.fan2)
        text = self.postpone()
        self.assertEqual(self.notices(), [])
        self.assertEqual(self.notices(self.fan2), [f'{text} Votre billet reste valable.'])

    def test_postponement_is_not_announced_to_a_buyer_refunded_after_the_scan(self):
        self.refunded_ticket(scanned=True)
        self.postpone()
        self.assertEqual(self.notices(), [])

    def test_postponement_with_a_refunded_order_and_a_valid_one(self):
        self.refunded_ticket()
        self.free_ticket()
        text = self.postpone()
        self.assertEqual(self.notices(), [f'{text} Votre billet reste valable.'])

    def test_postponement_does_not_call_a_scanned_ticket_valid(self):
        self.free_ticket()
        Ticket.objects.filter(holder_id=self.fan.pk).update(status=Ticket.USED)
        text = self.postpone()
        self.assertEqual(self.notices(), [f"{text} Votre billet a déjà été scanné à l'entrée."])

    def test_cancellation_is_not_announced_to_a_refunded_buyer(self):
        self.refunded_ticket()
        self.cancel()
        self.assertEqual(self.notices(), [])

    def test_cancellation_of_a_free_ticket_mentions_no_refund(self):
        self.free_ticket()
        self.cancel()
        self.assertEqual(self.notices(), [self.CANCELLED])

    def test_cancellation_of_a_paid_ticket_announces_the_refund_request(self):
        self.paid_ticket(self.paid)
        self.cancel()
        self.assertEqual(self.notices(), [self.CANCELLED_WITH_REFUND])
        self.assertEqual(Refund.objects.count(), 1)

    def test_cancellation_with_a_refunded_order_and_a_free_ticket_mentions_no_refund(self):
        self.refunded_ticket()
        self.free_ticket()
        self.cancel()
        self.assertEqual(self.notices(), [self.CANCELLED])

    def test_cancellation_with_a_refunded_order_and_a_paid_one_announces_one_request(self):
        self.refunded_ticket()
        self.paid_ticket(self.paid)
        self.cancel()
        self.assertEqual(self.notices(), [self.CANCELLED_WITH_REFUND])
        self.assertEqual(TicketOrder.objects.filter(refund_requested_at__isnull=False).count(), 1)

    def test_cancellation_after_a_postponement(self):
        self.paid_ticket(self.paid)
        text = self.postpone()
        self.cancel()
        self.assertCountEqual(self.notices(), [f'{text} Votre billet reste valable.', self.CANCELLED_WITH_REFUND])

    def test_cancellation_after_a_partial_refund_asks_for_the_rest(self):
        order = self.paid_ticket(self.paid)
        Refund.objects.create(
            payment=Payment.objects.get(), amount=Decimal('4.00'), currency='USD', status=states.R_REFUNDED,
            reason_code='geste', idempotency_key='partiel')
        services.on_refund_changed({
            'purpose_type': 'ticket', 'purpose_id': str(order.pk), 'refund_status': 'REFUNDED', 'is_full': False})
        self.assertEqual(order.tickets.get().status, Ticket.VALID)
        self.cancel()
        self.assertEqual(self.notices(), [self.CANCELLED_WITH_REFUND])
        self.assertEqual(Refund.objects.get(status=states.R_REQUESTED).amount, Decimal('6.00'))

    def test_cancellation_with_a_free_and_a_paid_ticket_announces_the_refund_request(self):
        self.free_ticket()
        self.paid_ticket(self.paid)
        self.cancel()
        self.assertEqual(self.notices(), [self.CANCELLED_WITH_REFUND])


class DeletedHolderTests(TransactionTestCase):
    """Un détenteur au compte supprimé ne prive pas les autres de l'avis d'annulation ou de report.

    Transactions réelles : SQLite ne vérifie la clé étrangère de `Notification.user` qu'à la validation, un
    `TestCase` ne verrait donc pas l'échec de la livraison."""

    POSTPONED = ('events.notify_holders_of_postponement', 'Événement reporté')
    CANCELLED = ('events.notify_holders_of_cancellation', 'Événement annulé')

    def setUp(self):
        from apps.identity.models import ProviderProfile
        self.owner, gone, self.present = (self.account(name) for name in ('organisateur', 'supprime', 'present'))
        profile = ProviderProfile.objects.create(user=self.owner, display_name='Démo Services')
        start = timezone.now() + timedelta(days=10)
        self.event = Event.objects.create(
            organizer_context_type='PROVIDER', organizer_context_id=profile.pk, created_by_id=self.owner.pk,
            title='Concert', description='Fictif.', city_id=self.owner.pk, venue_name='Salle', starts_at=start,
            ends_at=start + timedelta(hours=3), status=Event.PUBLISHED)
        self.kind = TicketType.objects.create(
            event=self.event, name='Gratuit', price=0, currency='USD', quota=50, max_per_order=5)
        self.give_ticket(gone)
        self.give_ticket(self.present)
        gone.delete()
        dispatch_outbox_now()

    def account(self, name):
        from apps.identity.models import User
        return User.objects.create_user(email=f'{name}@example.com', password='x', full_name=name)

    def give_ticket(self, user):
        order = TicketOrder.objects.create(
            event=self.event, ticket_type=self.kind, buyer_id=user.pk, quantity=1, unit_price=0, total_amount=0,
            currency='USD', status=TicketOrder.CONFIRMED, idempotency_key='k1')
        Ticket.objects.create(order=order, sequence=0, event=self.event, ticket_type=self.kind, holder_id=user.pk)

    def postpone(self):
        later = self.event.starts_at + timedelta(days=5)
        services.postpone(self.owner, self.event.pk, later, later + timedelta(hours=3))

    def notified(self, title):
        return list(Notification.objects.filter(title=title).values_list('user_id', flat=True))

    def assertDelivered(self, handler, title):
        delivery = OutboxDelivery.objects.get(handler=handler)
        self.assertEqual((delivery.status, delivery.last_error), ('done', ''))
        self.assertEqual(self.notified(title), [self.present.pk])

    def test_cancellation_reaches_the_remaining_holder(self):
        services.cancel(self.owner, self.event.pk)
        dispatch_outbox_now()
        self.assertDelivered(*self.CANCELLED)

    def test_postponement_reaches_the_remaining_holder(self):
        self.postpone()
        dispatch_outbox_now()
        self.assertDelivered(*self.POSTPONED)

    def test_a_replayed_event_notifies_only_once(self):
        handler, title = self.POSTPONED
        notify = subscribers.notifications_services.notify

        def notify_then_fail(**kwargs):
            notify(**kwargs)
            raise RuntimeError

        self.postpone()
        with mock.patch.object(subscribers.notifications_services, 'notify', notify_then_fail):
            dispatch_outbox_now()
        self.assertEqual(self.notified(title), [])  # échec en cours de lot : rien n'est gardé
        for _ in range(2):  # reprise après l'échec, puis rejeu d'une livraison déjà traitée
            platform_services.requeue(OutboxDelivery.objects.filter(handler=handler))
            dispatch_outbox_now()
            self.assertDelivered(handler, title)

    def test_accounts_are_read_in_batches_not_one_by_one(self):
        others = [self.account(f'detenteur{i}') for i in range(4)]
        for user in others:
            self.give_ticket(user)
        self.postpone()
        with mock.patch.object(subscribers, 'HOLDER_BATCH', 3), CaptureQueriesContext(connection) as queries:
            dispatch_outbox_now()
        self.assertCountEqual(self.notified('Événement reporté'), [u.pk for u in (self.present, *others)])
        table = connection.ops.quote_name('identity_user')
        reads = [q for q in queries.captured_queries if f'FROM {table}' in q['sql']]
        self.assertEqual(len(reads), 2)  # 6 détenteurs, lots de 3

    def test_nothing_personal_is_logged(self):
        services.cancel(self.owner, self.event.pk)
        with self.assertNoLogs('apps', level='DEBUG'), self.assertNoLogs('apps.platform_core', level='DEBUG'):
            dispatch_outbox_now()


class QrPayloadSerialisationTests(EventsBase):
    def test_public_detail_exposes_no_buyer_data(self):
        event = self.create_event()
        kind = self.add_type(event)
        self.paid_ticket(kind)
        text = json.dumps(self.anon.get(reverse('events-detail', args=[event.pk])).json())
        for private in ('Zorglub', 'fan@example.com', str(self.fan.pk), 'CPT1.', 'revenue', 'quota'):
            self.assertNotIn(private, text)

    def test_expire_command_runs(self):
        from django.core.management import call_command
        output = io.StringIO()
        call_command('expire_ticket_orders', stdout=output)
        self.assertIn('Commandes expirées : 0', output.getvalue())


class OrganizationFilterTests(EventsBase):
    def test_organization_filter_scopes_and_validates(self):
        event = self.create_event()
        self.create_event(published=False, title='Brouillon')
        url = reverse('events-list')
        rows = self.anon.get(url, {'organization': str(self.org.pk)}).json()['results']
        self.assertEqual([r['id'] for r in rows], [str(event.pk)])
        self.assertEqual(self.anon.get(url, {'organization': str(self.fan.pk)}).json()['count'], 0)
        self.assertEqual(self.anon.get(url, {'organization': 'oups'}).status_code, 400)

    def test_calendar_organization_filter(self):
        start = (timezone.localtime() + timedelta(days=40)).replace(day=10, hour=18, minute=0, second=0, microsecond=0)
        self.create_event(starts_at=start.isoformat(), ends_at=(start + timedelta(hours=3)).isoformat())
        url = reverse('events-calendar')
        params = {'city': self.city.slug, 'month': f'{start:%Y-%m}'}
        self.assertEqual(self.anon.get(url, {**params, 'organization': str(self.org.pk)}).json()['count'], 1)
        self.assertEqual(self.anon.get(url, {**params, 'organization': str(self.fan.pk)}).json()['count'], 0)
        self.assertEqual(self.anon.get(url, {**params, 'organization': 'oups'}).status_code, 400)

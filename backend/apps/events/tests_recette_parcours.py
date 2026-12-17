"""Recette QA-L2 : visiteur anonyme, calendrier, inscription par OTP, billets, webhook signé, QR, contrôle d'entrée."""
from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.identity.models import User
from apps.identity.testing import LEGAL_ACCEPTANCE_PAYLOAD
from apps.notifications.models import Notification
from apps.payments import services as payment_services
from apps.payments.models import FakeProviderEntry, Payment, Refund
from apps.payments.providers.base import ProviderTimeout
from apps.payments.providers.fake import FakeProvider, build_event_body
from apps.platform_core.testing import dispatch_outbox_now

from . import tests as base
from .models import Event, Ticket, TicketOrder

PHONE = '+243820000123'


class _Journey(base.EventsBase):
    def register_by_otp(self, phone=PHONE, password='Mot2passe!Recette'):
        """Parcours réel : OTP, inscription, connexion, jeton JWT."""
        client, sent = APIClient(), {}

        def fake_sms(number, code, purpose):
            sent[number] = code

        with mock.patch('apps.identity.views.send_otp_sms', fake_sms):
            response = client.post(reverse('otp_request'), {'phone': phone, 'purpose': 'REGISTER'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        data = {'full_name': 'Visiteuse Recette', 'phone': phone, 'password': password, **LEGAL_ACCEPTANCE_PAYLOAD}
        wrong = '000000' if sent[phone] != '000000' else '111111'
        refused = client.post(reverse('register'), {**data, 'otp_code': wrong}, format='json')
        self.assertEqual(refused.status_code, 400, refused.content)
        response = client.post(reverse('register'), {**data, 'otp_code': sent[phone]}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        login = client.post(reverse('token_obtain_pair'), {'phone': phone, 'password': password}, format='json')
        self.assertEqual(login.status_code, 200, login.content)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.json()['access']}")
        return client, User.objects.get(phone=phone)

    def order(self, client, ticket_type, quantity=1, last4='0001', key=None):
        body = {'ticket_type_id': str(ticket_type.pk), 'quantity': quantity}
        if ticket_type.price > 0:
            body['payment'] = {'method': 'MPESA', 'msisdn': f'+24381000{last4}'}
        return client.post(reverse('events-order-create', args=[ticket_type.event_id]), body, format='json',
                           HTTP_IDEMPOTENCY_KEY=key or self.key())


class FullJourneyTests(_Journey):
    def test_QAL2_visitor_to_entrance(self):
        event = self.create_event()
        paid = self.add_type(event, price='10.00', quota=10)
        free = self.add_type(event, price='0', quota=10, name='Invitation')

        # Visiteur anonyme : calendrier puis fiche, sans donnée privée.
        month = f'{timezone.localtime(event.starts_at):%Y-%m}'
        calendar = self.anon.get(reverse('events-calendar'), {'city': str(self.city.id), 'month': month})
        self.assertEqual(calendar.status_code, 200, calendar.content)
        self.assertEqual(calendar.json()['count'], 1)
        detail = self.anon.get(reverse('events-detail', args=[event.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn('owner@example.com', detail.content.decode())
        self.assertNotIn('quota', detail.json()['ticket_types'][0])
        self.assertEqual(self.order(self.anon, paid).status_code, 401)

        client, user = self.register_by_otp()

        # Billets gratuits : émis aussitôt ; billets payants : rien avant le webhook signé.
        gratuit = self.order(client, free, quantity=2)
        self.assertEqual(gratuit.status_code, 201, gratuit.content)
        self.assertEqual((gratuit.json()['status'], len(gratuit.json()['tickets']), gratuit.json()['payment']),
                         ('CONFIRMED', 2, None))
        payant = self.order(client, paid, quantity=3)
        self.assertEqual(payant.status_code, 201, payant.content)
        body = payant.json()
        self.assertEqual((body['status'], body['total_amount'], body['tickets']), ('PENDING_PAYMENT', '30.00', []))
        self.assertFalse(body['payment']['is_paid'])
        self.assertNotIn(msisdn_full := '+243810000001', payant.content.decode(), msisdn_full)
        self.deliver_all()
        order = client.get(reverse('events-order-detail', args=[body['id']])).json()
        self.assertEqual((order['status'], len(order['tickets']), order['payment']['is_paid']), ('CONFIRMED', 3, True))

        listing = client.get(reverse('events-tickets')).json()
        self.assertEqual(listing['count'], 5)
        tokens = [row['qr_token'] for row in listing['results']]
        self.assertEqual(len(set(tokens)), 5)
        for token in tokens:
            self.assertNotIn('Visiteuse', token)
            self.assertNotIn(user.pk.hex, token)

        # Contrôle des entrées : accepté, double scan, falsifié, autre événement.
        # Le jour J approche : la fenêtre d'ouverture des scans (12 h avant le début par défaut) est atteinte.
        Event.objects.filter(pk=event.pk).update(starts_at=timezone.now() + timedelta(hours=1))
        first = self.scan(event, tokens[0])
        self.assertEqual(first.status_code, 200, first.content)
        second = self.scan(event, tokens[0])
        self.assertEqual((second.status_code, second.json()['code']), (409, 'ticket_already_used'))
        self.assertIn('first_scanned_at', second.json())
        prefix, ticket_hex, signature = tokens[1].split('.')
        forged_signature = ('A' if signature[0] != 'A' else 'B') + signature[1:]
        other_ticket = tokens[2].split('.')[1]
        for forged in (f'{prefix}.{ticket_hex}.{forged_signature}', f'{prefix}.{other_ticket}.{signature}',
                       f'CPT2.{ticket_hex}.{signature}', tokens[1][:-1], 'n importe quoi', '', None, 42,
                       {'a': 1}, 'x' * 5000):
            response = self.scan(event, forged)
            self.assertEqual((response.status_code, response.json().get('code')), (400, 'ticket_invalid'), forged)
        other_event = self.create_event(title='Autre concert de démonstration')
        self.assertEqual(self.scan(other_event, tokens[1]).json()['code'], 'ticket_invalid')
        # Aucun des scans refusés n'a consommé le billet ; le porteur ne peut pas valider lui-même.
        self.assertEqual(client.post(reverse('events-check-in', args=[event.pk]), {'token': tokens[1]},
                                     format='json').status_code, 404)
        self.assertEqual(self.scan(event, tokens[1], user=self.analyst).status_code, 403)
        self.assertEqual(self.scan(event, tokens[1]).status_code, 200)

        summary = self.client_for(self.owner).get(reverse('events-summary', args=[event.pk])).json()
        self.assertEqual((summary['totals']['issued'], summary['totals']['checked_in']), (5, 2))
        self.assertEqual(summary['revenue'], [{'currency': 'USD', 'amount': '30.00'}])

    def test_QAL2_forged_or_unsigned_webhook_issues_nothing(self):
        event = self.create_event()
        ticket_type = self.add_type(event)
        client, _ = self.register_by_otp()
        response = self.order(client, ticket_type, last4='0004')
        payment = Payment.objects.get()
        body = self.event_body(payment)
        self.assertEqual(self.webhook(body, signed=False).status_code, 401)
        self.assertEqual(self.webhook(body, secret='faux-secret').status_code, 401)
        self.assertEqual(self.webhook(body, timestamp=1_000_000).status_code, 401)
        dispatch_outbox_now()
        self.assertEqual(Ticket.objects.count(), 0)
        self.assertEqual(TicketOrder.objects.get(pk=response.json()['id']).status, 'PENDING_PAYMENT')
        for _ in range(3):  # rejeu du webhook valide : une seule émission
            self.assertEqual(self.webhook(body).status_code, 200)
            dispatch_outbox_now()
        self.assertEqual(Ticket.objects.count(), 1)

    def test_QAL2_network_cut_retry_never_charges_twice(self):
        event = self.create_event()
        ticket_type = self.add_type(event)
        client, _ = self.register_by_otp()
        key = self.key()
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout('coupure')):
            first = self.order(client, ticket_type, key=key)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.json()['status'], 'PENDING_PAYMENT')
        again = self.order(client, ticket_type, key=key)
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again['Idempotent-Replayed'], 'true')
        self.order(client, ticket_type, key=key)
        self.assertEqual((TicketOrder.objects.count(), Payment.objects.count(), FakeProviderEntry.objects.count()),
                         (1, 1, 1))
        self.deliver_all()
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertEqual(self.order(client, ticket_type, quantity=2, key=key).json()['code'], 'idempotency_conflict')

    def test_QAL2_quota_failure_expiry_and_late_confirmation(self):
        event = self.create_event()
        ticket_type = self.add_type(event, quota=2)
        client, _ = self.register_by_otp()
        failed = self.order(client, ticket_type, quantity=2, last4='0002')
        self.deliver_all()
        self.assertEqual(TicketOrder.objects.get(pk=failed.json()['id']).status, 'CANCELLED')
        slow = self.order(client, ticket_type, quantity=2, last4='0004')
        sold_out = self.buy(ticket_type)
        self.assertEqual((sold_out.status_code, sold_out.json()['code']), (409, 'sold_out'))
        TicketOrder.objects.filter(pk=slow.json()['id']).update(reserved_until=timezone.now() - timedelta(seconds=1))
        call_command('expire_ticket_orders', verbosity=0)
        self.paid_ticket(ticket_type, quantity=2)  # la place libérée est revendue
        self.deliver_all()  # puis la confirmation tardive du premier arrive
        entry = FakeProviderEntry.objects.get(
            merchant_reference=Payment.objects.get(purpose_id=slow.json()['id']).public_reference)
        self.webhook(build_event_body(entry))
        dispatch_outbox_now()
        late = client.get(reverse('events-order-detail', args=[slow.json()['id']])).json()
        self.assertEqual((late['status'], late['refund_requested'], late['tickets']), ('CANCELLED', True, []))
        self.assertEqual(Ticket.objects.count(), 2)
        self.assertEqual(Refund.objects.count(), 1)
        self.assertEqual(Refund.objects.get().status, 'REQUESTED')

    def test_QAL2_cancellation_invalidates_tickets_and_notifies(self):
        event = self.create_event()
        ticket_type = self.add_type(event)
        client, user = self.register_by_otp()
        order = self.order(client, ticket_type)
        self.deliver_all()
        token = client.get(reverse('events-tickets')).json()['results'][0]['qr_token']
        pending = self.order(client, ticket_type, last4='0004')
        response = self.client_for(self.owner).post(
            reverse('events-cancel', args=[event.pk]), {'message': 'Annulé.'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        dispatch_outbox_now()
        self.assertEqual(self.scan(event, token).json()['code'], 'ticket_cancelled')
        self.assertIsNone(client.get(reverse('events-tickets')).json()['results'][0]['qr_token'])
        self.assertTrue(Notification.objects.filter(user=user, title='Événement annulé').exists())
        self.assertEqual(Refund.objects.count(), 1)
        self.assertEqual(self.order(client, ticket_type).json()['code'], 'event_not_on_sale')
        self.assertEqual(self.anon.get(reverse('events-list')).json()['count'], 0)
        for name in ('events-order-detail',):
            self.assertEqual(client.get(reverse(name, args=[order.json()['id']])).json()['status'], 'CANCELLED')
        self.assertEqual(client.get(reverse('events-order-detail', args=[pending.json()['id']])).json()['status'],
                         'CANCELLED')

    def test_QAL2_invalid_requests_isolation_empty_lists_and_pagination(self):
        client, _ = self.register_by_otp()
        self.assertEqual(client.get(reverse('events-tickets')).json(),
                         {'count': 0, 'next': None, 'previous': None, 'results': []})
        self.assertEqual(self.anon.get(reverse('events-list')).json()['results'], [])
        self.assertEqual(self.anon.get(reverse('events-calendar')).status_code, 400)
        self.assertEqual(self.anon.get(reverse('events-calendar'),
                                       {'city': str(self.city.id), 'month': '2026-13'}).status_code, 400)
        event = self.create_event()
        ticket_type = self.add_type(event, price='0', quota=50, max_per_order=5)
        url = reverse('events-order-create', args=[event.pk])
        for body in ({}, {'ticket_type_id': str(ticket_type.pk), 'quantity': 0},
                     {'ticket_type_id': str(ticket_type.pk), 'quantity': -1},
                     {'ticket_type_id': str(ticket_type.pk), 'quantity': 6},
                     {'ticket_type_id': str(ticket_type.pk), 'quantity': 1, 'price': '0'},
                     {'ticket_type_id': 'abc', 'quantity': 1}):
            response = client.post(url, body, format='json', HTTP_IDEMPOTENCY_KEY=self.key())
            self.assertEqual(response.status_code, 400, (body, response.content))
        self.assertEqual(client.post(url, {'ticket_type_id': str(ticket_type.pk), 'quantity': 1},
                                     format='json').json()['code'], 'idempotency_key_required')
        order = self.order(client, ticket_type, quantity=5)
        self.assertEqual(self.order(client, ticket_type).json()['code'], 'ticket_limit_reached')
        stranger = self.client_for(self.fan2)
        ticket_id = order.json()['tickets'][0]['id']
        self.assertEqual(stranger.get(reverse('events-ticket-detail', args=[ticket_id])).status_code, 404)
        self.assertEqual(stranger.get(reverse('events-order-detail', args=[order.json()['id']])).status_code, 404)
        page = client.get(reverse('events-tickets'), {'page_size': 2}).json()
        self.assertEqual((page['count'], len(page['results'])), (5, 2))
        self.assertIsNotNone(page['next'])
        self.assertEqual(client.get(reverse('events-tickets'), {'page': 99}).status_code, 404)

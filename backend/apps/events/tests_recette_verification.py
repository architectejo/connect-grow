"""Recette QA REM-2 (personnel) : vérification d'authenticité d'un billet sans consommation, bout en bout."""
import json
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.identity.models import Membership, Organization
from apps.moderation.models import AuditLog
from apps.payments import services as payment_services
from apps.payments.models import Payment

from . import tests as base
from .models import Event, EventsSettings, Ticket


class VerificationJourneyTests(base.EventsBase):
    def setUp(self):
        super().setUp()
        start = timezone.now() + timedelta(hours=2)  # fenêtre de scan ouverte
        self.event = self.create_event(starts_at=start.isoformat(), ends_at=(start + timedelta(hours=3)).isoformat())
        self.kind = self.add_type(self.event, quota=20)

    def verify(self, event, token, user=None):
        return self.client_for(user or self.owner).post(
            reverse('events-verify-ticket', args=[event.pk]), {'token': token}, format='json')

    def bought(self, user=None, quantity=1, last4='0001'):
        order = self.paid_ticket(self.kind, user=user, quantity=quantity)
        return list(order.tickets.order_by('created_at'))

    def test_REM2_purchase_verify_checkin_reverify(self):
        ticket = self.bought()[0]
        token = self.token(ticket)
        client = self.client_for(self.fan)
        # Le porteur voit son jeton dans son billet ; le code court est imprimé.
        shown = client.get(reverse('events-ticket-detail', args=[ticket.pk])).json()
        self.assertEqual(shown['qr_token'], token)

        first = self.verify(self.event, token, user=self.editor)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()['status'], 'authentic')
        self.assertEqual(first.json()['event_status'], 'PUBLISHED')
        # Répétée : toujours authentique, billet jamais consommé.
        for _ in range(3):
            self.assertEqual(self.verify(self.event, token).json()['status'], 'authentic')
        ticket.refresh_from_db()
        self.assertEqual((ticket.status, ticket.checked_in_at, ticket.checked_in_by_id), (Ticket.VALID, None, None))
        # Code court en minuscules, avec espaces.
        self.assertEqual(self.verify(self.event, f'  {ticket.code.lower()} ').json()['status'], 'authentic')
        # Check-in ensuite, puis revérification.
        self.assertEqual(self.scan(self.event, token).json()['result'], 'accepted')
        used = self.verify(self.event, token).json()
        self.assertEqual(used['status'], 'used')
        self.assertIn('checked_in_at', used)
        self.assertEqual(self.verify(self.event, ticket.code).json()['status'], 'used')
        self.assertEqual(self.scan(self.event, token).json()['code'], 'ticket_already_used')
        # La vérification n'a pas créé de TICKET_CHECKED_IN supplémentaire.
        self.assertEqual(AuditLog.objects.filter(action='TICKET_CHECKED_IN').count(), 1)

    def test_REM2_no_personal_data_and_no_token_in_audit(self):
        ticket = self.bought()[0]
        token = self.token(ticket)
        response = self.verify(self.event, token)
        text = response.content.decode()
        for secret in ('Zorglub', 'fan@example.com', self.fan.pk.hex, str(self.fan.pk), '+243', token, ticket.code,
                       'owner@example.com'):
            self.assertNotIn(secret, text)
        self.assertEqual(set(response.json()), {'status', 'ticket_type', 'event', 'event_status'})
        self.verify(self.event, ticket.code)
        for entry in AuditLog.objects.filter(action='TICKET_VERIFIED'):
            self.assertNotIn(token, entry.details)
            self.assertNotIn(token.split('.')[2], entry.details)
            self.assertNotIn(ticket.code, entry.details)
            self.assertNotIn('Zorglub', entry.details)
        self.assertEqual(AuditLog.objects.filter(action='TICKET_VERIFIED').count(), 2)

    def test_REM2_two_organizations_are_isolated(self):
        ticket = self.bought()[0]
        token = self.token(ticket)
        boss = self.user('boss-b@example.com', 'Patron B')
        org_b = Organization.objects.create(name='Autre Organisation', org_type='ENTREPRISE')
        Membership.objects.create(organization=org_b, user=boss, role='OWNER')
        # Organisation B n'a aucun accès à l'événement de A.
        self.assertEqual(self.verify(self.event, token, user=boss).status_code, 404)
        self.assertEqual(AuditLog.objects.filter(action='TICKET_VERIFIED').count(), 0)
        # Le billet de A présenté sur un événement de B : non reconnu, identique à un faux.
        client_b, header_b = self.client_for(boss), {'HTTP_X_CONTEXT_TYPE': 'ORGANIZATION'}
        from apps.payments.tests_support import ctx_header
        response = client_b.post(reverse('events-manage'), self.event_data(title='Événement de B'), format='json',
                                 **ctx_header('ORGANIZATION', org_b.pk))
        self.assertEqual(response.status_code, 201, response.content)
        event_b = Event.objects.get(pk=response.json()['id'])
        crossed = self.verify(event_b, token, user=boss)
        self.assertEqual(crossed.status_code, 200)
        self.assertEqual(json.loads(crossed.content), {'status': 'not_recognized'})
        crossed_code = self.verify(event_b, ticket.code, user=boss)
        self.assertEqual(json.loads(crossed_code.content), {'status': 'not_recognized'})
        # Le propriétaire de A n'a pas accès à B.
        self.assertEqual(self.verify(event_b, token).status_code, 404)

    def test_REM2_buyer_analyst_and_anonymous_are_refused(self):
        ticket = self.bought()[0]
        token = self.token(ticket)
        self.assertEqual(self.verify(self.event, token, user=self.fan).status_code, 404)  # acheteur non-staff
        self.assertEqual(self.verify(self.event, token, user=self.fan2).status_code, 404)
        self.assertEqual(self.verify(self.event, token, user=self.analyst).status_code, 403)  # sans capacité de scan
        anon = self.anon.post(reverse('events-verify-ticket', args=[self.event.pk]), {'token': token}, format='json')
        self.assertEqual(anon.status_code, 401)
        self.assertEqual(self.client_for(self.owner).get(reverse('events-verify-ticket', args=[self.event.pk])).status_code,
                         405)
        self.assertEqual(self.verify(self.event, token).status_code, 200)
        # Événement inexistant.
        import uuid
        missing = self.client_for(self.owner).post(
            reverse('events-verify-ticket', args=[uuid.uuid4()]), {'token': token}, format='json')
        self.assertEqual(missing.status_code, 404)

    def test_REM2_not_recognized_is_uniform_and_robust(self):
        ticket = self.bought()[0]
        good = self.token(ticket)
        prefix, ident, signature = good.split('.')
        forged = f'{prefix}.{ident}.{("A" if signature[0] != "A" else "B") + signature[1:]}'
        bad_inputs = [forged, good[:-1], f'CPT2.{ident}.{signature}', 'n importe quoi', '', None, 42, {'a': 1}, ['x'],
                      'x' * 5000, 'TKT-AAAAAAAA', 'tkt-0000', 'TKT-ABCDEFG', ticket.code + 'X', 'é.é.é', '\x00']
        bodies = set()
        for value in bad_inputs:
            response = self.verify(self.event, value)
            self.assertEqual(response.status_code, 200, (value, response.content))
            bodies.add(response.content)
        self.assertEqual(len(bodies), 1)
        # Corps sans champ "token", corps non JSON-objet.
        client = self.client_for(self.owner)
        url = reverse('events-verify-ticket', args=[self.event.pk])
        self.assertEqual(json.loads(client.post(url, {}, format='json').content), {'status': 'not_recognized'})
        self.assertEqual(json.loads(client.post(url, [1, 2], format='json').content), {'status': 'not_recognized'})
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.VALID)

    def test_REM2_refunded_ticket_is_cancelled(self):
        ticket = self.bought()[0]
        token = self.token(ticket)
        staff = self.user('finance@example.com', 'Finance')
        staff.is_superuser = staff.is_staff = True
        staff.save()
        with self.settings(PAYMENTS_DEMO_STAFF_BYPASS=True):
            refund = payment_services.open_refund_request(Payment.objects.get().pk, reason_code='test',
                                                          idempotency_key='r-rec-0001')
            payment_services.approve_refund(refund.pk, staff)
        self.deliver_all()
        result = self.verify(self.event, token).json()
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(self.verify(self.event, ticket.code).json()['status'], 'cancelled')
        self.assertEqual(self.scan(self.event, token).json()['code'], 'ticket_cancelled')

    def test_REM2_cancelled_event_reports_event_status(self):
        tickets = self.bought(quantity=2)
        paid_token = self.token(tickets[0])
        response = self.client_for(self.owner).post(
            reverse('events-cancel', args=[self.event.pk]), {'message': 'Annulé.'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.deliver_all()
        result = self.verify(self.event, paid_token)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()['status'], 'cancelled')
        self.assertEqual(result.json()['event_status'], 'CANCELLED')
        # Billet resté VALID dans un événement annulé : le statut d'événement le dit.
        Ticket.objects.filter(pk=tickets[1].pk).update(status=Ticket.VALID)
        again = self.verify(self.event, self.token(tickets[1])).json()
        self.assertEqual(again['status'], 'authentic')
        self.assertEqual(again['event_status'], 'CANCELLED')

    def test_REM2_quota_throttle_window_and_audit(self):
        ticket = self.bought()[0]
        token = self.token(ticket)
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.SINGLETON_ID, defaults={'verify_per_hour_per_account': 3})
        for _ in range(3):
            self.assertEqual(self.verify(self.event, token).status_code, 200)
        for _ in range(4):
            refused = self.verify(self.event, token)
            self.assertEqual(refused.status_code, 429)
            self.assertTrue(3500 <= int(refused['Retry-After']) <= 3601, refused['Retry-After'])
        self.assertEqual(AuditLog.objects.filter(action='TICKET_VERIFY_THROTTLED').count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='TICKET_VERIFIED').count(), 3)  # refus non comptés
        # Le check-in n'est pas bloqué par le quota de vérification.
        self.assertEqual(self.scan(self.event, token).json()['result'], 'accepted')
        # Un autre compte de l'équipe n'est pas limité.
        self.assertEqual(self.verify(self.event, token, user=self.editor).status_code, 200)
        # Réglage relevé : reprise immédiate.
        EventsSettings.objects.filter(pk=EventsSettings.SINGLETON_ID).update(verify_per_hour_per_account=50)
        self.assertEqual(self.verify(self.event, token).status_code, 200)
        # Fenêtre glissante : les anciennes entrées sortent de la fenêtre.
        AuditLog.objects.filter(action='TICKET_VERIFIED', actor=self.owner).update(
            created_at=timezone.now() - timedelta(hours=2))
        EventsSettings.objects.filter(pk=EventsSettings.SINGLETON_ID).update(verify_per_hour_per_account=3)
        self.assertEqual(self.verify(self.event, token).status_code, 200)

    def test_REM2_default_quota_is_configurable_not_hardcoded(self):
        self.assertEqual(EventsSettings.objects.get_or_create(pk=EventsSettings.SINGLETON_ID)[0]
                         .verify_per_hour_per_account, 600)

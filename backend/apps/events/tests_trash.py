"""ECA-06-S7 : corbeille des événements (mise en corbeille, restauration, suppression définitive, purge)."""
import json
import re
from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import RequestFactory, SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.common.factories import make_test_image
from apps.identity import capabilities
from apps.identity.models import ProviderProfile
from apps.identity.testing import make_closing, make_suspended
from apps.moderation.models import AuditLog
from apps.payments.models import Payment
from apps.payments.tests_support import ctx_header
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now
from apps.social import content
from apps.social.models import SocialPost
from apps.social.providers import FakeSocialProvider

from . import services
from .models import Event, EventsSettings, Ticket, TicketOrder, TicketType
from .tests import EventsBase
from .tests_capabilities import ACTORS, HTTP_EXPECTED, OK, PERMISSION, EventRightsBase, http_outcome, undone

TRASH_LIST = reverse('events-trash-list')


class PublicOutputsMixin:
    """Toutes les sorties publiques d'un événement à venir d'une organisation. Réutilisable pour d'autres retraits (S6)."""

    def public_outputs(self, event) -> dict:
        """`{sortie: l'événement y figure}`. Une fiche répond 200 ou 404, jamais autre chose."""
        def listed(route, key='results', **params):
            response = self.anon.get(reverse(route), params)
            self.assertEqual(response.status_code, 200, response.content)
            rows = response.json()[key]
            cards = rows if key == 'results' else [card for day in rows for card in day['events']]
            return str(event.pk) in {card['id'] for card in cards}

        def served(route, *args):
            status = self.anon.get(reverse(route, args=args)).status_code
            self.assertIn(status, (200, 404), route)
            return status == 200

        def published_on_social():
            try:
                content.build('EVENT', event.pk)
            except content.ContentUnavailable:
                return False
            return True

        city, month = str(event.city_id), f'{timezone.localtime(event.starts_at):%Y-%m}'
        organizer = {'organizer_type': event.organizer_context_type, 'organizer_id': str(event.organizer_context_id)}
        outputs = {
            'liste': listed('events-list'), 'liste du mois': listed('events-list', city=city, month=month),
            'événements d\'une organisation': listed('events-list', organization=str(event.organizer_context_id)),
            'événements d\'un organisateur': listed('events-list', **organizer),
            'calendrier': listed('events-calendar', 'days', city=city, month=month),
            'fiche': served('events-detail', event.pk), 'agenda': served('events-ics', event.pk),
            'aperçu de partage': served('share', 'event', str(event.pk)), 'publication sociale': published_on_social(),
        }
        if hasattr(services, 'public_home_events'):  # accueil agrégé (PERF-1b), une fois présent dans cette base
            cards = services.public_home_events(RequestFactory().get('/'), 50)
            outputs['accueil'] = str(event.pk) in {card['id'] for card in cards}
        return outputs

    def assert_absent_from_public_outputs(self, event):
        self.assertEqual({name for name, visible in self.public_outputs(event).items() if visible}, set())

    def assert_in_every_public_output(self, event):
        self.assertEqual({name for name, visible in self.public_outputs(event).items() if not visible}, set())


@contextmanager
def before_next_lock(action):
    """Fait passer `action` en entier, transaction comprise, juste avant la prochaine transaction du service : comme une
    requête concurrente qui a obtenu le verrou la première. Le verrou ouvre toujours la transaction
    (`test_the_lock_comes_first`), rien ne peut donc être lu entre les deux."""
    pending = [action]

    def atomic(*args, **kwargs):
        if pending:
            pending.pop()()
        return transaction.atomic(*args, **kwargs)
    with mock.patch.object(services, 'transaction', SimpleNamespace(atomic=atomic)):
        yield
    assert not pending, "aucune transaction ouverte : l'opération concurrente n'a pas eu lieu"


class TrashBase(PublicOutputsMixin, EventsBase):
    def act(self, action, event, user=None, **body):
        return self.client_for(user or self.owner).post(
            reverse(f'events-{action}', args=[event.pk]), body, format='json')

    def trashed(self, **overrides):
        event = self.create_event(**overrides)
        self.assertEqual(self.act('trash', event).status_code, 200)
        event.refresh_from_db()
        return event

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json().get('code')), (status, code), response.content)

    def assert_in_trash(self, event, expected=True):
        event.refresh_from_db()
        self.assertEqual(event.deleted_at is not None, expected)

    def audits(self, event, action):
        return AuditLog.objects.filter(target_id=event.pk, action=action)

    def trash_ids(self):
        client, header = self.organizer()
        return [row['id'] for row in client.get(TRASH_LIST, **header).json()['results']]

    def managed_ids(self):
        client, header = self.organizer()
        return [row['id'] for row in client.get(reverse('events-manage'), **header).json()['results']]


class MoveToTrashTests(TrashBase):
    def test_a_published_event_leaves_every_output_and_enters_the_trash(self):  # CA-1
        event = self.create_event()
        self.add_type(event, price='0')
        self.assert_in_every_public_output(event)
        response = self.act('trash', event, user=self.editor)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assert_in_trash(event)
        body = response.json()
        self.assertEqual((body['status'], body['ticketing_available'], body['ticket_types'][0]['on_sale']),
                         ('PUBLISHED', False, False))
        self.assertEqual(body['deleted_at'], timezone.localtime(event.deleted_at).isoformat())
        self.assertEqual(body['purge_at'], timezone.localtime(event.deleted_at + timedelta(days=30)).isoformat())
        self.assert_absent_from_public_outputs(event)
        self.assertEqual((self.managed_ids(), self.trash_ids()), ([], [str(event.pk)]))

    def test_a_draft_enters_the_trash_too(self):  # CA-1
        event = self.create_event(published=False)
        self.assertEqual(self.act('trash', event, user=self.editor).json()['status'], 'DRAFT')
        self.assertEqual((self.managed_ids(), self.trash_ids()), ([], [str(event.pk)]))

    def test_a_live_event_has_no_trash_date(self):
        event = self.create_event()
        body = self.client_for(self.owner).get(reverse('events-manage-detail', args=[event.pk])).json()
        self.assertEqual((body['deleted_at'], body['purge_at']), (None, None))

    def test_the_purge_date_follows_the_setting(self):  # CA-9
        event = self.trashed()
        EventsSettings.objects.update(trash_retention_days=10)
        client, header = self.organizer()
        row = client.get(TRASH_LIST, **header).json()['results'][0]
        self.assertEqual(row['purge_at'], timezone.localtime(event.deleted_at + timedelta(days=10)).isoformat())

    def test_the_trash_shows_the_last_arrival_first_and_only_its_own_context(self):
        first, second = self.trashed(), self.trashed(title='Second concert')
        self.assertEqual(self.trash_ids(), [str(second.pk), str(first.pk)])
        profile = ProviderProfile.objects.create(user=self.fan, display_name='Fan Services', bio='Atelier')
        client = self.client_for(self.fan)
        self.assertEqual(client.get(TRASH_LIST, **ctx_header('PROVIDER', profile.pk)).json()['count'], 0)
        self.assertEqual(client.get(TRASH_LIST, **ctx_header('ORGANIZATION', self.org.pk)).status_code, 403)
        self.assert_refused(client.get(TRASH_LIST), 403, 'organizer_context_required')

    def test_trashing_twice_changes_nothing_more(self):
        event = self.trashed()
        self.assertEqual(self.act('trash', event).status_code, 200)
        since = event.deleted_at
        event.refresh_from_db()
        self.assertEqual((event.deleted_at, self.audits(event, 'EVENT_TRASHED').count()), (since, 1))

    def test_an_ordered_event_is_refused_whatever_the_state_of_the_order(self):  # CA-2
        event = self.create_event()
        self.buy(self.add_type(event, price='0'))
        order = TicketOrder.objects.get()
        self.assertEqual(Ticket.objects.count(), 1)  # billet gratuit
        for status, _ in TicketOrder.STATUS_CHOICES:
            with self.subTest(status=status):
                TicketOrder.objects.filter(pk=order.pk).update(status=status)
                self.assert_refused(self.act('trash', event), 409, 'event_has_orders')
                self.assert_in_trash(event, False)
        self.assertEqual(self.act('cancel', event).status_code, 200)
        self.assert_refused(self.act('trash', event), 409, 'event_has_orders')  # annulé, mais la vente a eu lieu
        self.assertEqual((self.audits(event, 'EVENT_TRASHED').count(), Ticket.objects.count()), (0, 1))

    def test_a_pending_paid_order_is_enough_to_refuse(self):  # CA-2
        event = self.create_event()
        self.assertEqual(self.buy(self.add_type(event)).json()['status'], 'PENDING_PAYMENT')
        self.assert_refused(self.act('trash', event), 409, 'event_has_orders')

    def test_nothing_else_answers_on_a_trashed_event(self):  # CA-4
        event = self.create_event()
        kind, paid = self.add_type(event, price='0'), self.add_type(event, name='Payant')
        self.act('trash', event)
        before = Event.objects.filter(pk=event.pk).values().get()
        client = self.client_for(self.owner)
        later = (timezone.now() + timedelta(days=30)).isoformat()
        detail = reverse('events-manage-detail', args=[event.pk])
        answers = {
            'commander un billet gratuit': self.buy(kind), 'commander un billet payant': self.buy(paid),
            'lire': client.get(detail), 'modifier': client.patch(detail, {'venue_name': 'Autre'}, format='json'),
            'publier': self.act('publish', event), 'reporter': self.act('postpone', event, starts_at=later, ends_at=later),
            'annuler': self.act('cancel', event), 'bilan': client.get(reverse('events-summary', args=[event.pk])),
            'scanner': self.act('check-in', event, token='CPT1.x.y'),
            'vérifier': self.act('verify-ticket', event, token='CPT1.x.y'),
            'ajouter un type': self.act('ticket-types', event, name='VIP', price='5.00', currency='USD', quota=5),
            'modifier un type': client.patch(
                reverse('events-ticket-type-detail', args=[event.pk, kind.pk]), {'quota': 5}, format='json'),
        }
        for action, response in answers.items():
            with self.subTest(action=action):
                self.assert_refused(response, 404, 'not_found')
        after = Event.objects.filter(pk=event.pk).values().get()
        self.assertEqual({**after, 'lock_seq': None}, {**before, 'lock_seq': None})
        self.assertEqual((TicketOrder.objects.count(), Payment.objects.count(), TicketType.objects.count()), (0, 0, 2))

    def test_a_queued_social_post_is_never_sent(self):  # CA-12
        FakeSocialProvider.sent, FakeSocialProvider.fail_with = [], None
        response = self.client_for(self.owner).put(
            reverse('social-connection', args=[self.org.pk]),
            {'page_id': '1234567890', 'page_name': 'Page', 'access_token': 'EAAB-secret-token-123456'}, format='json')
        self.assertIn(response.status_code, (200, 201), response.content)
        event = self.create_event()
        dispatch_outbox_now()
        self.assertEqual(SocialPost.objects.get().status, SocialPost.PENDING)
        self.act('trash', event)
        call_command('publish_social_posts', stdout=StringIO())
        self.assertEqual((FakeSocialProvider.sent, SocialPost.objects.get().status), ([], SocialPost.FAILED))


class ConcurrencyTests(TrashBase):
    """CA-3 : commande et corbeille prennent le même verrou ; la seconde voit ce que la première a écrit."""

    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.kind = self.add_type(self.event, price='0')

    def test_an_order_that_locks_first_keeps_the_event_out_of_the_trash(self):
        with before_next_lock(lambda: self.buy(self.kind)):
            self.assert_refused(self.act('trash', self.event), 409, 'event_has_orders')
        self.assert_in_trash(self.event, False)
        self.assertEqual((TicketOrder.objects.count(), Ticket.objects.count()), (1, 1))

    def test_a_trash_that_locks_first_refuses_the_order(self):
        for kind in (self.kind, self.add_type(self.event, name='Payant')):
            Event.objects.filter(pk=self.event.pk).update(deleted_at=None)
            with self.subTest(prix=kind.price):
                with before_next_lock(lambda: services.move_to_trash(self.owner, self.event.pk)):
                    self.assert_refused(self.buy(kind), 404, 'not_found')
                self.assert_in_trash(self.event)
                self.assertEqual((TicketOrder.objects.count(), Payment.objects.count()), (0, 0))

    def test_the_lock_comes_first(self):
        """Une lecture avant le verrou rendrait la suite périmée sous MySQL (`common/locking.py`)."""
        old = {'deleted_at': timezone.now() - timedelta(days=31)}
        operations = (
            ('commander', {}, lambda: self.buy(self.kind)),
            ('mettre à la corbeille', {}, lambda: services.move_to_trash(self.owner, self.event.pk)),
            ('restaurer', old, lambda: services.restore_from_trash(self.owner, self.event.pk)),
            ('supprimer', {**old, 'published_at': None}, lambda: services.delete_permanently(self.owner, self.event.pk, confirmed=True)),
            ('purger', old, services.purge_trash), ('modifier', {}, lambda: self.act('cancel', self.event)),
        )
        for name, state, operation in operations:
            with self.subTest(operation=name), undone(), CaptureQueriesContext(connection) as queries:
                Event.objects.filter(pk=self.event.pk).update(**{'deleted_at': None, **state})
                operation()
                statements = [query['sql'] for query in queries]
                locks = [rank for rank, sql in enumerate(statements) if 'SET "lock_seq"' in sql]
                self.assertTrue(locks)
                self.assertTrue(statements[locks[0] - 1].startswith('SAVEPOINT'), statements[locks[0] - 1])

    def erase(self):
        services.move_to_trash(self.owner, self.event.pk)
        services.purge_trash(timezone.now() + timedelta(days=31))

    def test_an_event_erased_meanwhile_is_not_found(self):
        """Le verrou d'une ligne disparue ne doit pas donner une erreur 500."""
        with before_next_lock(self.erase):
            self.assert_refused(self.buy(self.kind), 404, 'not_found')
        self.assertEqual(TicketOrder.objects.count(), 0)
        for action in ('cancel', 'trash'):
            self.event = self.create_event()
            with self.subTest(action=action), before_next_lock(self.erase):
                self.assert_refused(self.act(action, self.event), 404, 'not_found')

    def test_an_event_erased_before_the_answer_is_not_found(self):
        """L'action a réussi, mais l'événement disparaît avant la relecture qui prépare la réponse."""
        for action, name in (('trash', 'move_to_trash'), ('postpone', 'postpone')):
            self.event, original = self.create_event(), getattr(services, name)

            def then_erased(*args, original=original):
                event = original(*args)
                Event.objects.filter(pk=event.pk).delete()
                return event
            later = (timezone.now() + timedelta(days=30)).isoformat()
            body = {'starts_at': later, 'ends_at': (timezone.now() + timedelta(days=31)).isoformat()}
            with self.subTest(action=action), mock.patch.object(services, name, then_erased):
                self.assert_refused(self.act(action, self.event, **body), 404, 'not_found')


class RestoreTests(TrashBase):
    def test_a_published_event_is_public_again(self):  # CA-5
        event = self.trashed()
        response = self.act('restore', event, user=self.editor)
        self.assertEqual((response.status_code, response.json()['status']), (200, 'PUBLISHED'))
        self.assertEqual((response.json()['deleted_at'], response.json()['purge_at']), (None, None))
        self.assert_in_every_public_output(event)
        self.assertEqual((self.managed_ids(), self.trash_ids()), ([str(event.pk)], []))

    def test_going_back_online_requires_the_right_to_publish(self):  # CA-5
        published, postponed = self.trashed(), self.trashed()
        Event.objects.filter(pk=postponed.pk).update(status=Event.POSTPONED)
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        for event in (published, postponed):
            response = self.act('restore', event)
            self.assert_refused(response, 403, 'DENY_RESTRICTION')
            self.assertEqual(response.json()['measure'], 'PUBLICATION_BLOCK')
            self.assert_in_trash(event)
            self.assertFalse(self.audits(event, 'EVENT_RESTORED').exists())

    def test_an_event_ended_in_the_trash_does_not_come_back(self):  # CA-5
        event = self.trashed()
        past = timezone.now() - timedelta(hours=1)
        Event.objects.filter(pk=event.pk).update(starts_at=past - timedelta(hours=2), ends_at=past)
        self.assert_refused(self.act('restore', event), 409, 'event_ended')
        self.assert_in_trash(event)

    def test_a_draft_comes_back_as_a_draft_with_its_ticket_types(self):  # CA-6
        event = self.create_event(published=False)
        kind = self.add_type(event)
        self.act('trash', event)
        past = timezone.now() - timedelta(hours=1)  # la date est passée pendant le séjour en corbeille
        Event.objects.filter(pk=event.pk).update(starts_at=past, ends_at=past + timedelta(hours=2))
        body = self.act('restore', event).json()
        self.assertEqual((body['status'], body['published_at']), ('DRAFT', None))
        self.assertEqual([row['id'] for row in body['ticket_types']], [str(kind.pk)])
        self.assert_refused(self.act('publish', event), 409, 'event_not_publishable')

    def test_a_draft_or_a_cancelled_event_needs_no_right_to_publish(self):
        draft, cancelled = self.create_event(published=False), self.create_event()
        self.assertEqual(self.act('cancel', cancelled).status_code, 200)
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        for event, status in ((draft, 'DRAFT'), (cancelled, 'CANCELLED')):
            with self.subTest(status=status):
                self.assertEqual(self.act('trash', event).status_code, 200)
                response = self.act('restore', event)
                self.assertEqual((response.status_code, response.json()['status']), (200, status))

    def test_a_live_event_is_neither_restored_nor_erased(self):
        event = self.create_event()
        self.assert_refused(self.act('restore', event), 409, 'event_not_in_trash')
        self.assert_refused(self.act('delete', event, confirm=True), 409, 'event_not_in_trash')
        self.assert_in_trash(event, False)


class PermanentDeletionTests(TrashBase):
    def with_photo(self):
        client, header = self.organizer()
        response = client.post(
            reverse('events-manage'), self.event_data(image=make_test_image()), format='multipart', **header)
        self.assertEqual(response.status_code, 201, response.content)
        event = Event.objects.get(pk=response.json()['id'])
        self.assertTrue(default_storage.exists(event.image.name))
        return event, event.image.name

    def test_the_event_its_ticket_types_and_its_photo_are_erased_and_the_audit_stays(self):  # CA-7
        event, photo = self.with_photo()
        self.add_type(event)
        self.act('trash', event)
        with self.captureOnCommitCallbacks() as callbacks:
            response = self.act('delete', event, confirm=True)
        self.assertEqual((response.status_code, response.content), (204, b''))
        self.assertTrue(default_storage.exists(photo))  # effacée seulement après validation de la transaction
        for callback in callbacks:
            callback()
        self.assertFalse(default_storage.exists(photo))
        self.assertEqual((Event.objects.count(), TicketType.objects.count(), self.trash_ids()), (0, 0, []))
        self.assertEqual(set(AuditLog.objects.filter(target_id=event.pk).values_list('action', flat=True)),
                         {'EVENT_CREATED', 'EVENT_TRASHED', 'EVENT_DELETED'})
        self.assert_refused(self.act('delete', event, confirm=True), 404, 'not_found')

    def test_the_trash_and_the_restoration_keep_the_photo(self):
        event, photo = self.with_photo()
        with self.captureOnCommitCallbacks(execute=True):
            self.act('trash', event)
            self.act('restore', event)
        event.refresh_from_db()
        self.assertEqual(event.image.name, photo)
        self.assertTrue(default_storage.exists(photo))

    def test_an_event_once_published_waits_for_the_purge(self):  # CA-7
        """Quel que soit son statut actuel : l'effacer aussitôt ferait disparaître les preuves d'une fraude."""
        event = self.trashed()
        for status, _ in Event.STATUS_CHOICES:
            Event.objects.filter(pk=event.pk).update(status=status)
            for body in ({'confirm': True}, {}):
                with self.subTest(status=status, body=body):
                    self.assert_refused(self.act('delete', event, **body), 409, 'event_was_published')
        self.assert_in_trash(event)
        self.assertFalse(self.audits(event, 'EVENT_DELETED').exists())
        self.assertEqual(services.purge_trash(event.deleted_at + timedelta(days=29)), (0, 0))
        self.assertEqual(services.purge_trash(event.deleted_at + timedelta(days=30)), (1, 0))
        self.assertFalse(Event.objects.exists())

    def test_the_confirmation_is_explicit(self):  # CA-7
        event = self.trashed(published=False)
        for body in ({}, {'confirm': False}, {'confirm': 'true'}, {'confirm': 1}):
            with self.subTest(body=body):
                self.assert_refused(self.act('delete', event, **body), 400, 'confirmation_required')
        self.assert_in_trash(event)
        self.assertFalse(self.audits(event, 'EVENT_DELETED').exists())

    def test_a_sale_is_never_erased_even_from_the_trash(self):
        """État normalement impossible : la commande est recontrôlée sous le verrou avant d'effacer."""
        event = self.create_event()
        self.buy(self.add_type(event))
        Event.objects.filter(pk=event.pk).update(deleted_at=timezone.now(), published_at=None)
        self.assert_refused(self.act('delete', event, confirm=True), 409, 'event_has_orders')
        self.assertEqual((Event.objects.count(), TicketOrder.objects.count(), Payment.objects.count()), (1, 1, 1))
        self.assertFalse(self.audits(event, 'EVENT_DELETED').exists())


class PurgeTests(TrashBase):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()

    def aged(self, days):
        event = self.trashed(title=f'Corbeille depuis {days} jours')
        Event.objects.filter(pk=event.pk).update(deleted_at=self.now - timedelta(days=days))
        return event

    def left(self):
        return set(Event.objects.values_list('pk', flat=True))

    def run_command(self, *args):
        out = StringIO()
        call_command('purge_event_trash', *args, stdout=out)
        return out.getvalue()

    def test_only_events_past_the_delay_are_erased_once(self):  # CA-8
        kept, exact, old, live = self.aged(29), self.aged(30), self.aged(31), self.create_event()
        for event in (kept, old):
            TicketType.objects.create(event=event, name='Standard', price=0, currency='USD', quota=5, max_per_order=1)
        self.assertEqual(services.purge_trash(self.now), (2, 0))
        self.assertEqual(self.left(), {kept.pk, live.pk})
        for event in (exact, old):
            self.assertIsNone(self.audits(event, 'EVENT_PURGED').get().actor)
        self.assertEqual(services.purge_trash(self.now), (0, 0))
        self.assertEqual(self.left(), {kept.pk, live.pk})
        self.assertEqual(TicketType.objects.get().event_id, kept.pk)

    def test_each_erased_event_is_announced_and_only_it(self):  # ECA-08-P
        kept, old = self.aged(29), self.aged(31)
        old.refresh_from_db()  # `aged` a redaté la mise en corbeille
        services.purge_trash(self.now)
        services.purge_trash(self.now)
        announced = OutboxEvent.objects.get(event_type='events.event_removed')
        self.assertEqual((announced.aggregate_id, announced.payload), (
            old.pk, {'event_id': str(old.pk), 'trashed_at': old.deleted_at.isoformat()}))
        self.assertIn(kept.pk, self.left())

    def test_the_delay_of_the_back_office_applies(self):  # CA-9
        event = self.aged(12)
        self.assertIn(' 0 événement', ' ' + self.run_command())
        EventsSettings.objects.update(trash_retention_days=60)
        self.run_command()
        self.assertEqual(self.left(), {event.pk})
        EventsSettings.objects.update(trash_retention_days=10)
        self.assertIn('1 événement', self.run_command())
        self.assertEqual(self.left(), set())

    def test_the_simulation_lists_without_writing(self):
        old, _ = self.aged(31), self.aged(5)
        audits = AuditLog.objects.count()
        out = self.run_command('--dry-run')
        self.assertIn(str(old.pk), out)
        self.assertIn('Simulation : 1 événement(s)', out)
        self.assertEqual((Event.objects.count(), AuditLog.objects.count()), (2, audits))

    def test_every_batch_is_processed(self):
        for _ in range(5):
            self.aged(31)
        with mock.patch.object(services, 'PURGE_BATCH', 2):
            self.assertEqual(services.purge_trash(self.now), (5, 0))
        self.assertEqual(self.left(), set())

    def test_a_failure_does_not_stop_the_others(self):
        events = [self.create_event() for _ in range(3)]
        self.buy(self.add_type(events[1], price='0'))  # commandé : jamais supprimé
        Event.objects.update(deleted_at=self.now - timedelta(days=31))
        with mock.patch.object(services, 'PURGE_BATCH', 1), self.assertLogs('apps.events.services', 'ERROR') as logs:
            with self.assertRaisesMessage(CommandError, '1 événement(s) non supprimé(s)'):
                self.run_command()
        self.assertEqual((self.left(), Ticket.objects.count()), ({events[1].pk}, 1))
        self.assertIn(str(events[1].pk), logs.output[0])

    def test_an_event_restored_or_erased_meanwhile_is_skipped(self):
        event = self.aged(31)
        with before_next_lock(lambda: services.restore_from_trash(self.owner, event.pk)):
            self.assertEqual(services.purge_trash(self.now), (0, 0))
        self.assert_in_trash(event, False)
        event = self.aged(31)
        Event.objects.filter(pk=event.pk).update(published_at=None)  # la suppression immédiate est réservée aux brouillons
        with before_next_lock(lambda: services.delete_permanently(self.owner, event.pk, confirmed=True)):
            self.assertEqual(services.purge_trash(self.now), (0, 0))

    def test_the_photo_is_erased_with_the_event(self):
        client, header = self.organizer()
        data = self.event_data(image=make_test_image())
        event = Event.objects.get(
            pk=client.post(reverse('events-manage'), data, format='multipart', **header).json()['id'])
        Event.objects.filter(pk=event.pk).update(deleted_at=self.now - timedelta(days=31))
        with self.captureOnCommitCallbacks(execute=True):
            services.purge_trash(self.now)
        self.assertFalse(default_storage.exists(event.image.name))


class AuditTests(TrashBase):
    def test_every_action_is_audited_with_its_author_and_context(self):  # CA-11
        event = self.create_event(published=False)
        for action in ('trash', 'restore', 'trash'):
            self.assertEqual(self.act(action, event, user=self.editor).status_code, 200)
        self.assertEqual(self.act('delete', event, user=self.editor, confirm=True).status_code, 204)
        for action, count in (('EVENT_TRASHED', 2), ('EVENT_RESTORED', 1), ('EVENT_DELETED', 1)):
            rows = list(self.audits(event, action))
            self.assertEqual(len(rows), count, action)
            for row in rows:
                self.assertEqual((row.actor, row.context_type, row.context_id), (self.editor, 'ORGANIZATION', self.org.pk))

    def test_the_audit_of_an_erased_event_still_identifies_it(self):
        title = 'Concert "gratuit"; status=DRAFT'
        draft = self.trashed(published=False, title=title, address='12, avenue de la Démo')
        self.act('delete', draft, confirm=True)
        published = self.trashed(title=title, address='12, avenue de la Démo')
        services.purge_trash(timezone.now() + timedelta(days=31))
        for event, action, status in ((draft, 'EVENT_DELETED', 'DRAFT'), (published, 'EVENT_PURGED', 'PUBLISHED')):
            with self.subTest(action=action):
                self.assertEqual(
                    self.audits(event, action).get().details,
                    f'status={status}; ticket_types=0; starts_at={event.starts_at.isoformat()}; '
                    f'ends_at={event.ends_at.isoformat()}; '
                    f'published_at={event.published_at.isoformat() if event.published_at else None}; '
                    f'title={json.dumps(title)}')


# --- Droits (CA-10) ----------------------------------------------------------------------------------------------------
RESTRICTED = '403 DENY_RESTRICTION PUBLICATION_BLOCK'
TRASH_ACTIONS = ('mettre à la corbeille', 'restaurer un brouillon', 'supprimer définitivement')


class TrashRightsTests(EventRightsBase):
    """7 acteurs x 5 actions x 3 états. `HTTP_EXPECTED` : mêmes attentes que l'annulation et que la liste gérée."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for (context_type, targets) in cls.events.items():
            context_id = cls.org.pk if context_type == 'ORGANIZATION' else cls.provider.pk
            for key, status in (('trashed draft', Event.DRAFT), ('trashed published', Event.PUBLISHED)):
                event = cls.make_event(context_type, context_id, status, timedelta(days=10))
                Event.objects.filter(pk=event.pk).update(deleted_at=timezone.now())
                targets[key] = event.pk

    def perform(self, actor, action):
        client = self.client_for(self.users[actor])
        context_type, context_id = (
            ('PROVIDER', self.provider.pk) if actor == 'PROVIDER' else ('ORGANIZATION', self.org.pk))
        if action == 'lire la corbeille':
            return http_outcome(client.get(TRASH_LIST, **ctx_header(context_type, context_id)))
        route, key = {
            'mettre à la corbeille': ('events-trash', 'published'), 'annuler': ('events-cancel', 'published'),
            'restaurer un brouillon': ('events-restore', 'trashed draft'),
            'restaurer un événement publié': ('events-restore', 'trashed published'),
            'supprimer définitivement': ('events-delete', 'trashed draft'),
        }[action]
        response = client.post(reverse(route, args=[self.events[context_type][key]]), {'confirm': True}, format='json')
        return OK if response.status_code == 204 else http_outcome(response)

    def expected(self, action, state):
        if action == 'lire la corbeille':
            return HTTP_EXPECTED['lister', state]
        row = HTTP_EXPECTED['tenir', state]
        if (action, state) == ('restaurer un événement publié', 'PUBLICATION_BLOCK'):
            return (RESTRICTED,) * 3 + row[3:]  # remettre en ligne, c'est publier
        return row

    def check_state(self, state):
        for action in (*TRASH_ACTIONS, 'restaurer un événement publié', 'lire la corbeille'):
            for actor, outcome in zip(ACTORS, self.expected(action, state), strict=True):
                with self.subTest(action=action, actor=actor), undone():
                    self.assertEqual(self.perform(actor, action), outcome)

    def test_active_organization(self):
        self.check_state('ACTIVE')

    def test_publication_block(self):
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.check_state('PUBLICATION_BLOCK')

    def test_closing_organization(self):
        make_closing(self.organization())
        self.check_state('CLOSING')

    def test_a_role_deprived_of_this_single_capability_loses_the_trash_only(self):
        """Audit d'ECA-06-S3 : les rôles d'`event.delete` et d'`event.cancel` sont les mêmes, une route qui contrôlerait la
        mauvaise capacité passerait donc inaperçue. On retire une seule capacité à l'éditeur, puis chacune des autres."""
        def without(capability):
            return mock.patch.dict(
                capabilities.CAPABILITIES, {capability: capabilities.CAPABILITIES[capability] - {'EDITOR'}})

        with without('event.delete'):
            for action in (*TRASH_ACTIONS, 'restaurer un événement publié'):
                with self.subTest(action=action), undone():
                    self.assertEqual(self.perform('EDITOR', action), PERMISSION)
                with self.subTest(action=action, actor='ADMIN'), undone():
                    self.assertEqual(self.perform('ADMIN', action), OK)
            with undone():
                self.assertEqual(self.perform('EDITOR', 'annuler'), OK)
        for capability in ('event.cancel', 'event.edit', 'event.publish', 'event.check_in'):
            for action in TRASH_ACTIONS:
                with self.subTest(capability=capability, action=action), without(capability), undone():
                    self.assertEqual(self.perform('EDITOR', action), OK)
        with without('event.publish'), undone():
            self.assertEqual(self.perform('EDITOR', 'restaurer un événement publié'), PERMISSION)

    def test_an_anonymous_visitor_is_refused(self):
        for route in ('events-trash', 'events-restore', 'events-delete'):
            url = reverse(route, args=[self.events['ORGANIZATION']['published']])
            self.assertEqual(self.client.post(url, {'confirm': True}, format='json').status_code, 401)
        self.assertEqual(self.client.get(TRASH_LIST).status_code, 401)


class SingleGateTests(SimpleTestCase):
    def test_only_the_service_reads_events_without_the_trash_filter(self):
        """Une lecture directe d'`Event` ailleurs que dans `services.py` montrerait un événement en corbeille."""
        folder = Path(__file__).parent
        sources = [path for path in folder.rglob('*.py')
                   if not path.name.startswith('tests') and 'migrations' not in path.parts and path.name != 'services.py']
        self.assertTrue({'views.py', 'serializers.py', 'subscribers.py'} <= {path.name for path in sources})
        direct = [path.name for path in sources if re.search(r'\bEvent\.(objects|_\w+_manager)', path.read_text('utf-8'))]
        self.assertEqual(direct, [])

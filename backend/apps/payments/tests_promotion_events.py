"""L'événement comme cible de promotion (ECA-08-S3) : achat, ciblage, surface, fin de la cible, statistiques.
Règles 2, 5, 7, 8 et 11."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalog.models import City, Commune
from apps.events import services as events_services
from apps.events.models import Event
from apps.events.tests import EventsBase
from apps.identity.models import Organization, User
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core import features
from apps.platform_core.models import OutboxDelivery, OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import promotions_services as ps
from .models import FakeProviderEntry, Payment, Promotion, ReconciliationCase, Refund
from .providers.base import ProviderTimeout
from .providers.fake import FakeProvider, deliver_entry
from .tests_promotion_credits import CreditBase
from .tests_support import ctx_header, fake_provider, msisdn

PROMOTIONS = '/api/v1/promotions/'
SPONSORED = '/api/v1/promotions/sponsored/'


@fake_provider
class EventPromotionBase(EventsBase):
    def setUp(self):
        super().setUp()
        self.event = self.create_event()

    def headers(self):
        return ctx_header('ORGANIZATION', self.org.pk)

    def promote(self, event=None, *, key=None, user=None, headers=None, last4='0001', package='BOOST_7_DEMO', **extra):
        body = {'target_type': 'EVENT', 'target_id': str((event or self.event).pk), 'package_code': package,
                'currency': 'USD', 'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}, **extra}
        return self.client_for(user or self.owner).post(
            PROMOTIONS, body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key(),
            **(self.headers() if headers is None else headers))

    def deliver(self):
        for entry in FakeProviderEntry.objects.all():
            deliver_entry(entry)
        dispatch_outbox_now()

    def active(self, event=None, **extra):
        response = self.promote(event, **extra)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        return promotion

    def slots(self, **params):
        response = self.client.get(SPONSORED, {'surface': 'events', **params})
        self.assertEqual(response.status_code, 200, response.content)
        return [s['target_id'] for s in response.json()['results']]

    def cancel(self):
        client, _ = self.organizer()
        response = client.post(f'/api/v1/events/manage/{self.event.pk}/cancel/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        dispatch_outbox_now()

    def purge(self):
        """Corbeille puis purge, au-delà du délai de conservation."""
        events_services.move_to_trash(self.owner, self.event.pk)
        self.assertEqual(events_services.purge_trash(timezone.now() + timedelta(days=31)), (1, 0))
        dispatch_outbox_now()


class PurchaseTests(EventPromotionBase):
    def test_paid_then_served_only_on_the_events_surface_and_labelled(self):
        response = self.promote()
        self.assertEqual((response.status_code, response.json()['status']), (201, 'PENDING_PAYMENT'))
        self.assertEqual(response.json()['target'], {'type': 'EVENT', 'id': str(self.event.pk)})
        self.assertEqual(self.slots(), [])  # jamais servie avant la confirmation signée
        self.deliver()
        body = self.client.get(SPONSORED, {'surface': 'events'}).json()
        slot, = body['results']
        self.assertEqual(
            (slot['sponsored'], slot['label'], slot['target_type'], slot['title'], slot['seller']),
            (True, 'Sponsorisé', 'EVENT', self.event.title, {'type': 'ORGANIZATION', 'id': str(self.org.pk)}))
        self.assertIn('date', slot)
        self.assertIn('tracking_token', slot)
        self.assertEqual(self.client.get(SPONSORED).json()['results'], [])  # pas sur la marketplace
        self.assertEqual(self.client.get(SPONSORED, {'surface': 'jobs'}).json()['results'], [])
        self.assertEqual(self.client.get(SPONSORED, {'surface': 'ailleurs'}).json()['results'], [])

    def test_credit_without_a_plan_is_refused_after_the_target_checks(self):
        response = self.promote(funding='CREDIT')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_ENTITLEMENT'))
        self.assertEqual(Promotion.objects.count(), 0)

    def test_foreign_context_missing_right_and_block(self):
        stranger = self.user('autre@example.com', 'Autre')
        response = self.promote(user=stranger, headers=ctx_header('USER', stranger.pk))
        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(self.promote(user=self.editor).status_code, 403)  # pas le droit d'acheter
        Organization.objects.filter(pk=self.org.pk).update(active_restriction_measures='PUBLICATION_BLOCK')
        self.assertEqual(self.promote().json()['code'], 'DENY_RESTRICTION')
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (0, 0))

    def test_only_a_public_and_unfinished_event(self):
        draft = self.create_event(published=False, title='Brouillon non public')
        self.assertEqual(self.promote(draft).json()['code'], 'target_not_promotable')
        Event.objects.filter(pk=self.event.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.promote().json()['code'], 'target_not_promotable')
        self.assertEqual(Payment.objects.count(), 0)

    def test_switch_off_refuses_the_purchase_and_serves_nothing(self):
        self.active()
        features.set_enabled('events', False)
        self.assertEqual(self.slots(), [])
        response = self.promote(package='BOOST_30_DEMO')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_type_disabled'))
        features.set_enabled('events', True)
        self.assertEqual(self.slots(), [str(self.event.pk)])

    def test_targeting_the_event_would_never_match_is_refused(self):
        elsewhere = City.objects.create(name='Lubumbashi')
        limete = Commune.objects.create(city=self.city, name='Limete')
        for extra in ({'city_id': str(elsewhere.pk)}, {'commune_id': str(limete.pk)}):
            response = self.promote(**extra)
            self.assertEqual((response.status_code, response.json()['code']), (400, 'targeting_unreachable'), extra)
        response = self.promote(category_id=str(self.category.pk))
        self.assertEqual(response.status_code, 400)
        self.assertIn('category_id', response.json())
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(self.promote(city_id=str(self.city.pk)).status_code, 201)
        self.assertEqual(self.promote(commune_id=str(self.commune.pk)).status_code, 201)

    def test_one_open_promotion_per_targeting(self):
        self.assertEqual(self.promote().status_code, 201)
        self.assertEqual(self.promote().json()['code'], 'promotion_already_open')


class DeliveryTests(EventPromotionBase):
    def test_the_event_must_match_the_consulted_filters(self):
        elsewhere = City.objects.create(name='Lubumbashi')
        limete = Commune.objects.create(city=self.city, name='Limete')
        self.active()
        mine = [str(self.event.pk)]
        category = self.default_category()
        for params in ({}, {'city': str(self.city.pk)}, {'commune': str(self.commune.pk)},
                       {'category': category.slug}, {'category': str(category.pk)}):
            self.assertEqual(self.slots(**params), mine, params)
        for params in ({'city': str(elsewhere.pk)}, {'commune': str(limete.pk)}, {'category': 'inconnue'},
                       {'city': 'illisible'}, {'exclude': str(self.event.pk)}):
            self.assertEqual(self.slots(**params), [], params)

    def test_the_number_of_queries_does_not_grow_with_the_promotions(self):
        def queries(expected):
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(len(self.slots()), expected)
            return len(captured)

        self.active()
        one = queries(1)
        for number in range(3):
            self.active(self.create_event(title=f'Concert numéro {number}'))
        self.assertEqual(queries(4), one)

    def test_a_commune_targeted_promotion_needs_that_commune(self):
        self.active(commune_id=str(self.commune.pk))
        self.assertEqual(self.slots(), [])
        self.assertEqual(self.slots(city=str(self.city.pk)), [])
        self.assertEqual(self.slots(commune=str(self.commune.pk)), [str(self.event.pk)])

    def test_a_trashed_or_finished_event_is_masked_without_changing_state(self):
        promotion = self.active()
        Event.objects.filter(pk=self.event.pk).update(deleted_at=timezone.now())
        self.assertEqual(self.slots(), [])
        Event.objects.filter(pk=self.event.pk).update(deleted_at=None, ends_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.slots(), [])
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.ACTIVE)


class EndOfTargetTests(EventPromotionBase):
    def test_cancellation_suspends_for_good_without_refund(self):
        promotion = self.active()
        self.cancel()
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertEqual(Refund.objects.count(), 0)
        case = ReconciliationCase.objects.get()
        self.assertEqual((case.case_type, case.status, case.payment_id),
                         ('PROMOTION_TARGET_ENDED', 'OPEN', promotion.payment_id))
        notice = Notification.objects.get(title="Promotion arrêtée")
        self.assertEqual((notice.user_id, notice.link), (self.owner.pk, f'/billing/promotions/{promotion.pk}'))
        ps.on_target_ended(Promotion.TARGET_EVENT, self.event.pk)  # rejeu : sans effet
        self.assertEqual((ReconciliationCase.objects.count(),
                          Notification.objects.filter(title="Promotion arrêtée").count()), (1, 1))
        self.assertEqual(AuditLog.objects.filter(action='PROMOTION_SUSPENDED').count(), 1)
        staff = User.objects.create_user(email='staff@example.com', password='x', full_name='Staff', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='change_promotion', content_type__app_label='payments'))
        staff = User.objects.get(pk=staff.pk)
        with self.assertRaises(Exception) as refused:
            ps.reinstate_promotion(promotion.pk, staff)
        self.assertEqual(refused.exception.get_codes(), 'promotion_not_reinstatable')

    def test_confirmation_after_cancellation_is_never_served(self):
        response = self.promote()
        self.cancel()
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason, promotion.starts_at),
                         (Promotion.SUSPENDED, 'target_unavailable', None))
        self.assertEqual(Refund.objects.count(), 1)  # demande à approuver, rien n'est remboursé seul
        self.assertEqual(ReconciliationCase.objects.count(), 1)
        self.deliver()  # webhook dupliqué : un seul effet
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))


    def test_a_confirmation_winning_the_race_with_the_cancellation_is_still_suspended(self):
        promotion = Promotion.objects.get(pk=self.promote().json()['id'])
        real = ps.lock_row

        def confirmed_just_before_the_lock(model, pk):
            Promotion.objects.filter(pk=promotion.pk, status=Promotion.PENDING_PAYMENT).update(
                status=Promotion.ACTIVE, starts_at=timezone.now(), ends_at=timezone.now() + timedelta(days=7))
            return real(model, pk)

        with mock.patch.object(ps, 'lock_row', confirmed_just_before_the_lock):
            ps.on_target_ended(Promotion.TARGET_EVENT, self.event.pk)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))

    def test_trashed_before_confirmation_is_never_served(self):
        response = self.promote()
        Event.objects.filter(pk=self.event.pk).update(deleted_at=timezone.now())
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason, promotion.starts_at),
                         (Promotion.SUSPENDED, 'target_unavailable', None))
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))
        self.assertEqual(Notification.objects.filter(title="Promotion non diffusée", user_id=self.owner.pk).count(), 1)

    def test_a_paid_promotion_already_suspended_is_also_reviewed_and_keeps_its_reason(self):
        promotion = self.active()
        Promotion.objects.filter(pk=promotion.pk).update(
            status=Promotion.SUSPENDED, status_reason='staff', suspended_at=timezone.now())
        self.cancel()
        ps.on_target_ended(Promotion.TARGET_EVENT, self.event.pk)  # rejeu : sans effet
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'staff'))
        self.assertEqual(ReconciliationCase.objects.get().case_type, 'PROMOTION_TARGET_ENDED')
        self.assertEqual(Notification.objects.filter(title="Promotion arrêtée").count(), 1)
        self.assertEqual(Refund.objects.count(), 0)

    def test_cancellation_of_a_pending_promotion_then_failed_payment(self):
        response = self.promote(last4='0002')
        self.cancel()
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.CANCELLED, 'payment_closed'))
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (0, 0))

    def test_replaying_a_purchase_never_submits_the_debit_for_a_finished_event(self):
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout()):
            first = self.promote(key='event-replay-0001')
        self.assertEqual(first.status_code, 201, first.content)
        self.cancel()
        with mock.patch.object(FakeProvider, 'create_payment') as submit:
            again = self.promote(key='event-replay-0001')
        self.assertEqual((again.status_code, again.json()['id']), (200, first.json()['id']))
        submit.assert_not_called()


class PurgedEventTests(EventPromotionBase):
    """ECA-08-P : la purge de la corbeille arrête la promotion, sans remboursement."""

    def effects(self):
        return (ReconciliationCase.objects.count(), Notification.objects.filter(title="Promotion arrêtée").count(),
                AuditLog.objects.filter(action='PROMOTION_SUSPENDED').count())

    def test_the_purge_suspends_reports_and_warns_without_refund(self):
        promotion = self.active()
        self.purge()
        self.assertFalse(Event.objects.filter(pk=self.event.pk).exists())
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        case = ReconciliationCase.objects.get()
        self.assertEqual((case.case_type, case.payment_id), ('PROMOTION_TARGET_ENDED', promotion.payment_id))
        self.assertIn("annulé ou supprimé", Notification.objects.get(title="Promotion arrêtée").content)
        self.assertEqual(Refund.objects.count(), 0)
        redelivered = OutboxDelivery.objects.filter(
            event__event_type='events.event_removed', handler='payments.suspend_promotions_on_event_removal'
        ).update(status=OutboxDelivery.PENDING, next_attempt_at=timezone.now())
        self.assertEqual(redelivered, 1)
        dispatch_outbox_now()
        self.assertEqual(self.effects(), (1, 1, 1))

    def purge_a_month_after_trashing(self, *, ended_days_ago):
        """Corbeille il y a 31 jours ; promotion échue depuis, avant la purge."""
        promotion = self.active()
        events_services.move_to_trash(self.owner, self.event.pk)
        now = timezone.now()
        Event.objects.filter(pk=self.event.pk).update(deleted_at=now - timedelta(days=31))
        Promotion.objects.filter(pk=promotion.pk).update(
            starts_at=now - timedelta(days=45), ends_at=now - timedelta(days=ended_days_ago))
        ps.expire_promotions()
        self.assertEqual(events_services.purge_trash(), (1, 0))
        dispatch_outbox_now()
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.EXPIRED)  # l'état échu n'est pas réécrit
        return promotion

    def test_a_promotion_ended_while_in_the_trash_is_still_reported(self):
        promotion = self.purge_a_month_after_trashing(ended_days_ago=20)
        case = ReconciliationCase.objects.get()
        self.assertEqual((case.case_type, case.payment_id), ('PROMOTION_TARGET_ENDED', promotion.payment_id))
        self.assertEqual(Notification.objects.filter(title="Promotion arrêtée").count(), 1)
        self.assertEqual(Refund.objects.count(), 0)

    def test_a_promotion_ended_before_the_trashing_reports_nothing(self):
        self.purge_a_month_after_trashing(ended_days_ago=40)
        self.assertEqual(self.effects(), (0, 0, 0))

    def test_a_cancelled_then_purged_event_is_reported_once(self):
        promotion = self.active()
        self.cancel()
        self.purge()
        self.assertEqual(OutboxEvent.objects.filter(event_type='events.event_removed').count(), 1)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertEqual(self.effects(), (1, 1, 1))

    def test_confirmation_after_the_purge_is_never_served(self):
        response = self.promote()
        self.purge()
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason, promotion.starts_at),
                         (Promotion.SUSPENDED, 'target_unavailable', None))
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))


class TargetEndpointAndStatsTests(EventPromotionBase):
    def url(self, pk=None, kind='event'):
        return f'{PROMOTIONS}targets/{kind}/{pk or self.event.pk}/'

    def test_target_follows_the_purchase_rights(self):
        body = self.client_for(self.owner).get(self.url(), **self.headers()).json()
        self.assertEqual(
            (body['type'], body['title'], body['city_id'], body['commune_id'], body['promotable'],
             body['allows_category']),
            ('EVENT', self.event.title, str(self.city.pk), str(self.commune.pk), True, False))
        self.assertEqual(self.client.get(self.url()).status_code, 401)
        self.assertEqual(self.client_for(self.editor).get(self.url(), **self.headers()).status_code, 403)
        stranger = self.user('autre@example.com', 'Autre')
        self.assertEqual(self.client_for(stranger).get(
            self.url(), **ctx_header('USER', stranger.pk)).status_code, 404)
        self.assertEqual(self.client_for(self.owner).get(self.url(kind='job'), **self.headers()).status_code, 404)
        features.set_enabled('events', False)
        response = self.client_for(self.owner).get(self.url(), **self.headers())
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_type_disabled'))

    def test_an_anonymous_call_is_refused(self):
        self.assertEqual(self.client.get(self.url(), **self.headers()).status_code, 401)

    def test_a_trashed_event_is_not_found(self):
        Event.objects.filter(pk=self.event.pk).update(deleted_at=timezone.now())
        self.assertEqual(self.client_for(self.owner).get(self.url(), **self.headers()).status_code, 404)
        self.assertEqual(self.promote().status_code, 404)

    def test_the_list_names_the_events_with_one_read_per_type(self):
        """ECA-08-B : titre dans « Mes promotions », nombre de lectures de cibles indépendant du nombre de lignes."""
        other = self.create_event(title='Deuxième concert de rentrée')
        self.active()
        self.active(other)
        read = events_services.get_promotion_targets
        with mock.patch.object(events_services, 'get_promotion_targets', side_effect=read) as reading:
            rows = self.client_for(self.owner).get(PROMOTIONS, **self.headers()).json()['results']
        self.assertEqual({row['target']['id']: row['target']['title'] for row in rows},
                         {str(self.event.pk): self.event.title, str(other.pk): other.title})
        self.assertEqual(reading.call_count, 1)

    def test_a_purged_event_has_no_title_in_the_list(self):
        self.active()
        self.purge()
        row = self.client_for(self.owner).get(PROMOTIONS, **self.headers()).json()['results'][0]
        self.assertIsNone(row['target']['title'])

    def test_statistics_name_the_event_and_carry_no_activity(self):
        promotion = self.active()
        response = self.client_for(self.owner).get(f'/api/v1/stats/promotions/{promotion.pk}/', **self.headers())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['target'],
                         {'type': 'EVENT', 'id': str(self.event.pk), 'name': self.event.title})
        self.assertIsNone(response.json()['target_activity'])


class CreditTests(CreditBase):
    def test_a_plan_credit_funds_an_event_and_cancellation_keeps_it_consumed(self):
        self.pay_and_activate()
        start = timezone.now() + timedelta(days=5)
        event = Event.objects.create(
            organizer_context_type='ORGANIZATION', organizer_context_id=self.org.pk, created_by_id=self.owner.pk,
            title='Forum de démonstration', description='Rencontre fictive.', city_id=self.city.pk,
            venue_name='Salle Exemple', starts_at=start, ends_at=start + timedelta(hours=2), status=Event.PUBLISHED,
            published_at=timezone.now())
        promotion = self.promoted(target_type='EVENT', target_id=str(event.pk))
        self.assertEqual((promotion.status, promotion.funding, promotion.target_type),
                         (Promotion.ACTIVE, 'CREDIT', 'EVENT'))
        ps.on_target_ended(Promotion.TARGET_EVENT, event.pk)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertFalse(promotion.credit_uses.filter(released_at__isnull=False).exists())  # pas d'automatisme

"""L'offre d'emploi comme cible de promotion (ECA-08-S4) : achat, ciblage, surface, fin de la cible, statistiques.
Règles 2, 5, 7, 8 et 11."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import City
from apps.common.exception_handler import CodedAPIException
from apps.common.testing_clock import OrderedClockMixin
from apps.identity.models import Organization, User
from apps.identity.testing import make_suspended
from apps.jobs.models import JobOffer
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core import features
from apps.platform_core.models import OutboxDelivery, OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import promotions_services as ps
from .models import FakeProviderEntry, Payment, Promotion, PromotionsSettings, ReconciliationCase, Refund
from .providers.base import ProviderTimeout
from .providers.fake import FakeProvider, deliver_entry
from .tests_promotion_credits import CreditBase
from .tests_support import PaymentsBase, ctx_header, fake_provider, msisdn

PROMOTIONS = '/api/v1/promotions/'
SPONSORED = '/api/v1/promotions/sponsored/'


def make_offer(organization, city, **fields):
    values = {
        'organization_id': organization.pk, 'title': 'Menuisier confirmé', 'contract_type': 'CDI',
        'description': 'Fabrication de meubles.', 'city_id': city.pk,
        'deadline': timezone.now() + timedelta(days=30), 'published_at': timezone.now(),
    }
    values.update(fields)
    return JobOffer.objects.create(**values)


@fake_provider
class JobPromotionBase(OrderedClockMixin, PaymentsBase):
    def setUp(self):
        super().setUp()
        self.job = make_offer(self.org, self.city)

    def headers(self):
        return ctx_header('ORGANIZATION', self.org.pk)

    def promote(self, job=None, *, key=None, user=None, headers=None, last4='0001', package='BOOST_7_DEMO', **extra):
        body = {'target_type': 'JOB', 'target_id': str((job or self.job).pk), 'package_code': package,
                'currency': 'USD', 'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}, **extra}
        return self.client_for(user or self.owner).post(
            PROMOTIONS, body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key(),
            **(self.headers() if headers is None else headers))

    def deliver(self):
        for entry in FakeProviderEntry.objects.all():
            deliver_entry(entry)
        dispatch_outbox_now()

    def active(self, job=None, **extra):
        response = self.promote(job, **extra)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        return promotion

    def slots(self, **params):
        response = self.client.get(SPONSORED, {'surface': 'jobs', **params})
        self.assertEqual(response.status_code, 200, response.content)
        return [s['target_id'] for s in response.json()['results']]

    def delete(self, *, dispatch=True):
        response = self.client_for(self.owner).delete(reverse('job_org_offer', args=[self.org.pk, self.job.pk]))
        self.assertEqual(response.status_code, 204, response.content)
        if dispatch:
            dispatch_outbox_now()


class PurchaseTests(JobPromotionBase):
    def test_paid_then_served_only_on_the_jobs_surface_and_labelled(self):
        response = self.promote()
        self.assertEqual((response.status_code, response.json()['status']), (201, 'PENDING_PAYMENT'))
        self.assertEqual(response.json()['target'], {'type': 'JOB', 'id': str(self.job.pk)})
        self.assertEqual(self.slots(), [])  # jamais servie avant la confirmation signée
        self.deliver()
        slot, = self.client.get(SPONSORED, {'surface': 'jobs'}).json()['results']
        self.assertEqual(
            (slot['sponsored'], slot['label'], slot['target_type'], slot['title'], slot['seller'], slot['image_url']),
            (True, 'Sponsorisé', 'JOB', self.job.title, {'type': 'ORGANIZATION', 'id': str(self.org.pk)}, None))
        self.assertIn('date', slot)
        self.assertIn('tracking_token', slot)
        for surface in ('marketplace', 'events'):
            self.assertEqual(self.client.get(SPONSORED, {'surface': surface}).json()['results'], [], surface)

    def test_foreign_context_missing_right_and_block(self):
        stranger = self.user_without_organization()
        response = self.promote(user=stranger, headers=ctx_header('USER', stranger.pk))
        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(self.promote(user=self.member('EDITOR')).status_code, 403)  # pas le droit d'acheter
        Organization.objects.filter(pk=self.org.pk).update(active_restriction_measures='PUBLICATION_BLOCK')
        self.assertEqual(self.promote().json()['code'], 'DENY_RESTRICTION')
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (0, 0))

    def user_without_organization(self):
        return User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')

    def test_an_offer_of_another_organization_is_not_found(self):
        other = make_offer(Organization.objects.create(name='Boutique Y', org_type='BOUTIQUE'), self.city)
        self.assertEqual(self.promote(other).status_code, 404)

    def test_only_an_open_offer_of_a_public_organization(self):
        draft = make_offer(self.org, self.city, status=JobOffer.STATUS_DRAFT, published_at=None)
        closed = make_offer(self.org, self.city, status=JobOffer.STATUS_CLOSED)
        expired = make_offer(self.org, self.city, deadline=timezone.now() - timedelta(minutes=1))
        for job in (draft, closed, expired):
            response = self.promote(job)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'target_not_promotable'), job.status)
        self.assertEqual(Payment.objects.count(), 0)

    def test_a_suspended_organization_is_no_longer_served(self):
        self.active()
        make_suspended(self.org)
        self.assertEqual(self.slots(), [])

    def test_switch_off_refuses_the_purchase_and_serves_nothing(self):
        self.active()
        features.set_enabled('jobs', False)
        self.assertEqual(self.slots(), [])
        response = self.promote(package='BOOST_30_DEMO')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_type_disabled'))
        features.set_enabled('jobs', True)
        self.assertEqual(self.slots(), [str(self.job.pk)])

    def test_targeting_the_offer_would_never_match_is_refused(self):
        elsewhere = City.objects.create(name='Lubumbashi')
        # Une offre d'emploi n'a pas de commune : un ciblage par commune ne la montrerait jamais.
        for extra in ({'city_id': str(elsewhere.pk)}, {'commune_id': str(self.commune.pk)}):
            response = self.promote(**extra)
            self.assertEqual((response.status_code, response.json()['code']), (400, 'targeting_unreachable'), extra)
        response = self.promote(category_id=str(self.category.pk))
        self.assertEqual(response.status_code, 400)
        self.assertIn('category_id', response.json())
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(self.promote(city_id=str(self.city.pk)).status_code, 201)


class DeliveryTests(JobPromotionBase):
    def test_city_filters_and_category_is_ignored(self):
        elsewhere = City.objects.create(name='Lubumbashi')
        self.active()
        mine = [str(self.job.pk)]
        for params in ({}, {'city': str(self.city.pk)}, {'category': 'illisible'},
                       {'category': str(self.category.pk)}):
            self.assertEqual(self.slots(**params), mine, params)
        for params in ({'city': str(elsewhere.pk)}, {'commune': str(self.commune.pk)}, {'city': 'illisible'},
                       {'exclude': str(self.job.pk)}):
            self.assertEqual(self.slots(**params), [], params)

    def test_the_number_of_queries_does_not_grow_with_the_promotions(self):
        def queries(expected):
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(len(self.slots()), expected)
            return len(captured)

        self.active()
        one = queries(1)
        for number in range(3):
            self.active(make_offer(self.org, self.city, title=f'Poste numéro {number}'))
        self.assertEqual(queries(4), one)

    def test_a_closed_offer_is_masked_then_served_again_without_changing_state(self):
        promotion = self.active()
        for changes in ({'status': JobOffer.STATUS_CLOSED},
                        {'deadline': timezone.now() - timedelta(minutes=1)}):
            JobOffer.objects.filter(pk=self.job.pk).update(**changes)
            self.assertEqual(self.slots(), [], changes)
            JobOffer.objects.filter(pk=self.job.pk).update(
                status=JobOffer.STATUS_PUBLISHED, deadline=timezone.now() + timedelta(days=30))
            self.assertEqual(self.slots(), [str(self.job.pk)], changes)
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        self.assertFalse(OutboxEvent.objects.filter(event_type='jobs.offer_removed').exists())


class EndOfTargetTests(JobPromotionBase):
    def test_deletion_suspends_for_good_without_refund(self):
        promotion = self.active()
        self.delete()
        self.assertEqual(OutboxEvent.objects.get(event_type='jobs.offer_removed').payload,
                         {'offer_id': str(self.job.pk)})
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertEqual(Refund.objects.count(), 0)
        case = ReconciliationCase.objects.get()
        self.assertEqual((case.case_type, case.payment_id), ('PROMOTION_TARGET_ENDED', promotion.payment_id))
        notice = Notification.objects.get(title="Promotion arrêtée")
        self.assertIn("L'offre d'emploi promue a été supprimée", notice.content)
        ps.on_target_ended(Promotion.TARGET_JOB, self.job.pk)  # rejeu : sans effet
        self.assertEqual((ReconciliationCase.objects.count(),
                          Notification.objects.filter(title="Promotion arrêtée").count()), (1, 1))
        self.assertEqual(AuditLog.objects.filter(action='PROMOTION_SUSPENDED').count(), 1)

    def test_confirmation_after_deletion_is_never_served(self):
        response = self.promote()
        self.delete()
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason, promotion.starts_at),
                         (Promotion.SUSPENDED, 'target_unavailable', None))
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))
        self.deliver()  # webhook dupliqué : un seul effet
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))

    def test_confirmation_on_a_closed_offer_is_never_served(self):
        response = self.promote()
        JobOffer.objects.filter(pk=self.job.pk).update(status=JobOffer.STATUS_CLOSED)
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_unavailable'))
        self.assertEqual(Refund.objects.count(), 1)  # demande à approuver, rien n'est remboursé seul


    def test_staff_cannot_reinstate_after_deletion(self):
        promotion = self.active()
        self.delete()
        staff = User.objects.create_user(email='staff@example.com', password='x', full_name='Staff', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='change_promotion', content_type__app_label='payments'))
        with self.assertRaises(Exception) as refused:
            ps.reinstate_promotion(promotion.pk, User.objects.get(pk=staff.pk))
        self.assertEqual(refused.exception.get_codes(), 'promotion_not_reinstatable')

    def test_a_double_delivery_of_the_removal_has_one_effect(self):
        self.active()
        self.delete()
        redelivered = OutboxDelivery.objects.filter(
            event__event_type='jobs.offer_removed', handler='payments.suspend_promotions_on_job_removal'
        ).update(status=OutboxDelivery.PENDING, next_attempt_at=timezone.now())
        self.assertEqual(redelivered, 1)
        dispatch_outbox_now()
        self.assertEqual(
            (ReconciliationCase.objects.count(), Notification.objects.filter(title="Promotion arrêtée").count(),
             AuditLog.objects.filter(action='PROMOTION_SUSPENDED').count()), (1, 1, 1))


class LateRemovalDeliveryTests(JobPromotionBase):
    """La suppression date de deux heures ; elle n'est traitée que maintenant, après le terme de la promotion."""

    def removed_two_hours_ago(self, *, ends_in_hours):
        promotion = self.active()
        self.delete(dispatch=False)
        now = timezone.now()
        OutboxEvent.objects.filter(event_type='jobs.offer_removed').update(created_at=now - timedelta(hours=2))
        Promotion.objects.filter(pk=promotion.pk).update(
            starts_at=now - timedelta(days=7), ends_at=now + timedelta(hours=ends_in_hours))
        return promotion

    def test_removed_before_the_end_is_still_reported(self):
        promotion = self.removed_two_hours_ago(ends_in_hours=-1)
        dispatch_outbox_now()
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertEqual(ReconciliationCase.objects.get().case_type, 'PROMOTION_TARGET_ENDED')
        self.assertEqual(Refund.objects.count(), 0)

    def test_already_expired_is_reported_without_rewriting_its_state(self):
        promotion = self.removed_two_hours_ago(ends_in_hours=-1)
        ps.expire_promotions()
        dispatch_outbox_now()
        ps.on_target_ended(Promotion.TARGET_JOB, self.job.pk, occurred_at=timezone.now() - timedelta(hours=2))
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.EXPIRED)
        self.assertEqual((ReconciliationCase.objects.count(),
                          Notification.objects.filter(title="Promotion arrêtée").count()), (1, 1))

    def test_ended_before_the_removal_reports_nothing(self):
        self.removed_two_hours_ago(ends_in_hours=-3)
        dispatch_outbox_now()
        self.assertEqual((ReconciliationCase.objects.count(),
                          Notification.objects.filter(title="Promotion arrêtée").count()), (0, 0))


class UnsubmittedPaymentTests(JobPromotionBase):
    """Coupure réseau à l'achat, puis rejeu de la même clé : droits et cible revérifiés avant tout débit."""

    KEY = 'job-replay-0001'

    def setUp(self):
        super().setUp()
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout()):
            self.first = self.promote(key=self.KEY, city_id=str(self.city.pk))
        self.assertEqual(self.first.status_code, 201, self.first.content)

    def replay(self):
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout()) as submit:
            response = self.promote(key=self.KEY, city_id=str(self.city.pk))
        return response, submit

    def test_unchanged_target_is_submitted_again_once(self):
        response, submit = self.replay()
        self.assertEqual((response.status_code, response.json()['id']), (200, self.first.json()['id']))
        submit.assert_called_once()
        self.assertEqual(Payment.objects.count(), 1)

    def test_a_right_removed_since_refuses_the_debit(self):
        Organization.objects.filter(pk=self.org.pk).update(active_restriction_measures='PUBLICATION_BLOCK')
        response, submit = self.replay()
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_RESTRICTION'))
        submit.assert_not_called()

    def test_promotions_turned_off_refuses_the_retransmission(self):
        PromotionsSettings.objects.filter(pk=PromotionsSettings.SINGLETON_ID).update(promotions_enabled=False)
        response, submit = self.replay()
        self.assertEqual((response.status_code, response.json()['code']), (503, 'payments_disabled'))
        submit.assert_not_called()

    def test_a_closed_offer_switch_or_city_change_never_debits(self):
        elsewhere = City.objects.create(name='Lubumbashi')
        for name, break_it, repair in (
            ('closed', lambda: JobOffer.objects.filter(pk=self.job.pk).update(status=JobOffer.STATUS_CLOSED),
             lambda: JobOffer.objects.filter(pk=self.job.pk).update(status=JobOffer.STATUS_PUBLISHED)),
            ('switch', lambda: features.set_enabled('jobs', False), lambda: features.set_enabled('jobs', True)),
            ('city', lambda: JobOffer.objects.filter(pk=self.job.pk).update(city_id=elsewhere.pk),
             lambda: JobOffer.objects.filter(pk=self.job.pk).update(city_id=self.city.pk)),
        ):
            break_it()
            response, submit = self.replay()
            self.assertEqual(response.status_code, 200, name)
            submit.assert_not_called()
            repair()


class ConfirmationTests(JobPromotionBase):
    def assert_never_served(self, response):
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason, promotion.starts_at),
                         (Promotion.SUSPENDED, 'target_unavailable', None))
        self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))

    def test_promotions_turned_off_before_the_confirmation(self):
        response = self.promote()
        PromotionsSettings.objects.filter(pk=PromotionsSettings.SINGLETON_ID).update(promotions_enabled=False)
        self.assert_never_served(response)

    def test_switch_turned_off_before_the_confirmation(self):
        response = self.promote()
        features.set_enabled('jobs', False)
        self.assert_never_served(response)

    def test_offer_moved_to_another_city_before_the_confirmation(self):
        response = self.promote(city_id=str(self.city.pk))
        JobOffer.objects.filter(pk=self.job.pk).update(city_id=City.objects.create(name='Lubumbashi').pk)
        self.assert_never_served(response)


class TargetEndpointAndStatsTests(JobPromotionBase):
    def url(self):
        return f'{PROMOTIONS}targets/job/{self.job.pk}/'

    def test_target_follows_the_purchase_rights(self):
        body = self.client_for(self.owner).get(self.url(), **self.headers()).json()
        self.assertEqual(
            (body['type'], body['title'], body['city_id'], body['commune_id'], body['promotable'],
             body['allows_category']),
            ('JOB', self.job.title, str(self.city.pk), None, True, False))
        self.assertEqual(self.client.get(self.url()).status_code, 401)
        self.assertEqual(self.client_for(self.member('EDITOR')).get(self.url(), **self.headers()).status_code, 403)
        features.set_enabled('jobs', False)
        response = self.client_for(self.owner).get(self.url(), **self.headers())
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_type_disabled'))

    def test_a_deleted_offer_is_not_found(self):
        self.delete()
        self.assertEqual(self.client_for(self.owner).get(self.url(), **self.headers()).status_code, 404)
        self.assertEqual(self.promote().status_code, 404)

    def test_statistics_name_the_offer_and_carry_no_activity(self):
        promotion = self.active()
        response = self.client_for(self.owner).get(f'/api/v1/stats/promotions/{promotion.pk}/', **self.headers())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['target'], {'type': 'JOB', 'id': str(self.job.pk), 'name': self.job.title})
        self.assertIsNone(response.json()['target_activity'])


class CreditTests(CreditBase):
    def test_a_plan_credit_funds_a_job_offer_and_deletion_keeps_it_consumed(self):
        self.pay_and_activate()
        job = make_offer(self.org, self.city)
        promotion = self.promoted(target_type='JOB', target_id=str(job.pk))
        self.assertEqual((promotion.status, promotion.funding, promotion.target_type),
                         (Promotion.ACTIVE, 'CREDIT', 'JOB'))
        ps.on_target_ended(Promotion.TARGET_JOB, job.pk)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertFalse(promotion.credit_uses.filter(released_at__isnull=False).exists())  # pas d'automatisme

    def test_credit_stays_releasable_when_the_removal_is_processed_after_the_term(self):
        self.pay_and_activate()
        promotion = self.promoted(target_type='JOB', target_id=str(make_offer(self.org, self.city).pk))
        now = timezone.now()
        Promotion.objects.filter(pk=promotion.pk).update(
            starts_at=now - timedelta(days=7), ends_at=now - timedelta(hours=1))
        ps.on_target_ended(Promotion.TARGET_JOB, promotion.target_id, occurred_at=now - timedelta(hours=2))
        ps.expire_promotions()  # l'échéance conserve le motif
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.EXPIRED, 'target_ended'))
        self.assertEqual(len(ps.release_credit(promotion, actor=self.moderator())), 1)

    def expired_before_the_news(self, *, removed_hours_ago):
        """La commande d'échéance passe avant la livraison de la suppression (ECA-08-X). Terme : il y a une heure."""
        self.pay_and_activate()
        promotion = self.promoted(target_type='JOB', target_id=str(make_offer(self.org, self.city).pk))
        now = timezone.now()
        Promotion.objects.filter(pk=promotion.pk).update(
            starts_at=now - timedelta(days=7), ends_at=now - timedelta(hours=1))
        ps.expire_promotions()
        for _ in range(2):  # le rejeu n'a aucun second effet
            ps.on_target_ended(Promotion.TARGET_JOB, promotion.target_id,
                               occurred_at=now - timedelta(hours=removed_hours_ago))
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.EXPIRED)
        return promotion

    def stopped_notices(self):
        return Notification.objects.filter(title="Promotion arrêtée").count()

    def test_an_expired_credit_promotion_is_reported_and_releasable_when_its_target_ended_before_the_term(self):
        promotion = self.expired_before_the_news(removed_hours_ago=2)
        self.assertEqual((promotion.status_reason, self.stopped_notices()), ('target_ended', 1))
        self.assertFalse(promotion.credit_uses.filter(released_at__isnull=False).exists())  # pas d'automatisme
        self.assertEqual(len(ps.release_credit(promotion, actor=self.moderator())), 1)

    def test_an_expired_credit_promotion_keeps_its_reason_when_its_target_ended_after_the_term(self):
        promotion = self.expired_before_the_news(removed_hours_ago=0)
        self.assertEqual((promotion.status_reason, self.stopped_notices()), ('period_elapsed', 0))

    def test_a_promotion_suspended_by_the_staff_then_expired_never_gives_its_credit_back(self):
        self.pay_and_activate()
        promotion = self.promoted(target_type='JOB', target_id=str(make_offer(self.org, self.city).pk))
        moderator = self.moderator()
        ps.suspend_promotion(promotion.pk, moderator, 'fraud')
        now = timezone.now()
        Promotion.objects.filter(pk=promotion.pk).update(
            starts_at=now - timedelta(days=7), ends_at=now - timedelta(hours=1))
        ps.expire_promotions()
        ps.on_target_ended(Promotion.TARGET_JOB, promotion.target_id, occurred_at=now - timedelta(hours=2))
        promotion.refresh_from_db()
        self.assertEqual((promotion.status_reason, self.stopped_notices()), ('period_elapsed', 0))
        with self.assertRaises(CodedAPIException):
            ps.release_credit(promotion, actor=moderator)

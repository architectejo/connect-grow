"""La campagne de dons comme cible de promotion (ECA-08-S5) : livrée coupée (ECA-01 absente), achat, surface, fin de la
cible, crédit. Règles 2, 5, 7, 8, 11 et 12."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.campaigns import services as campaigns_services
from apps.campaigns.models import Campaign, CampaignsSettings
from apps.identity.models import Membership, Organization, User
from apps.identity.testing import make_suspended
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


def make_campaign(organization_id, creator, **fields):
    values = {
        'organization_id': organization_id, 'created_by_id': creator.pk, 'title': 'Des livres pour Makala',
        'description': 'Une campagne fictive pour une bibliothèque.', 'funds_use': 'Achat de livres.',
        'goal_amount': Decimal('1000.00'), 'currency': 'USD', 'ends_at': timezone.now() + timedelta(days=30),
        'status': Campaign.ACTIVE, 'published_at': timezone.now(),
    }
    values.update(fields)
    return Campaign.objects.create(**values)


def open_campaign_promotions(opened=True):
    config = PromotionsSettings.get_solo()
    config.campaign_promotions_enabled = opened
    config.save()


@fake_provider
class CampaignPromotionBase(PaymentsBase):
    opened = True

    def setUp(self):
        super().setUp()
        self.ngo = Organization.objects.create(name='ONG Avenir', org_type='ONG')
        self.ngo_owner = User.objects.create_user(email='ong@example.com', password='x', full_name='Olivier')
        Membership.objects.create(organization=self.ngo, user=self.ngo_owner, role='OWNER')
        self.campaign = make_campaign(self.ngo.pk, self.ngo_owner)
        if self.opened:
            open_campaign_promotions()

    def headers(self):
        return ctx_header('ORGANIZATION', self.ngo.pk)

    def promote(self, campaign=None, *, key=None, user=None, headers=None, package='BOOST_7_DEMO', **extra):
        body = {'target_type': 'CAMPAIGN', 'target_id': str((campaign or self.campaign).pk), 'package_code': package,
                'currency': 'USD', 'payment': {'method': 'MPESA', 'msisdn': msisdn('0001')}, **extra}
        return self.client_for(user or self.ngo_owner).post(
            PROMOTIONS, body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key(),
            **(self.headers() if headers is None else headers))

    def deliver(self):
        for entry in FakeProviderEntry.objects.all():
            deliver_entry(entry)
        dispatch_outbox_now()

    def active(self, campaign=None):
        response = self.promote(campaign)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        return promotion

    def slots(self, **params):
        response = self.client.get(SPONSORED, {'surface': 'campaigns', **params})
        self.assertEqual(response.status_code, 200, response.content)
        return [s['target_id'] for s in response.json()['results']]

    def close(self, *, dispatch=True):
        campaigns_services.close(User.objects.get(pk=self.ngo_owner.pk), self.campaign.pk)
        if dispatch:
            dispatch_outbox_now()

    def target(self, user=None):
        return self.client_for(user or self.ngo_owner).get(
            f'{PROMOTIONS}targets/campaign/{self.campaign.pk}/', **self.headers())


class SwitchedOffByDefaultTests(CampaignPromotionBase):
    opened = False

    def test_delivered_switched_off(self):
        self.assertFalse(PromotionsSettings.get_solo().campaign_promotions_enabled)
        for response in (self.promote(), self.target()):
            self.assertEqual((response.status_code, response.json()['code']), (409, 'target_type_disabled'))
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (0, 0))

    def test_a_stranger_learns_nothing_from_the_switch(self):
        stranger = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')
        response = self.promote(user=stranger, headers=ctx_header('USER', stranger.pk))
        self.assertEqual(response.status_code, 404, response.content)


class PurchaseTests(CampaignPromotionBase):
    def test_paid_then_served_only_on_the_campaigns_surface_and_labelled(self):
        response = self.promote()
        self.assertEqual((response.status_code, response.json()['status']), (201, 'PENDING_PAYMENT'))
        self.assertEqual(response.json()['target'], {'type': 'CAMPAIGN', 'id': str(self.campaign.pk)})
        self.assertEqual(self.slots(), [])  # jamais servie avant la confirmation signée
        self.deliver()
        slot, = self.client.get(SPONSORED, {'surface': 'campaigns'}).json()['results']
        self.assertEqual(
            (slot['sponsored'], slot['label'], slot['target_type'], slot['title'], slot['seller'], slot['image_url']),
            (True, 'Sponsorisé', 'CAMPAIGN', self.campaign.title,
             {'type': 'ORGANIZATION', 'id': str(self.ngo.pk)}, None))
        for surface in ('marketplace', 'events', 'jobs'):
            self.assertEqual(self.client.get(SPONSORED, {'surface': surface}).json()['results'], [], surface)

    def test_targeting_is_refused_and_category_filter_ignored(self):
        for extra in ({'city_id': str(self.city.pk)}, {'commune_id': str(self.commune.pk)}):
            response = self.promote(**extra)
            self.assertEqual((response.status_code, response.json()['code']), (400, 'targeting_unreachable'), extra)
        response = self.promote(category_id=str(self.category.pk))
        self.assertEqual(response.status_code, 400)
        self.assertIn('category_id', response.json())
        self.assertEqual(Payment.objects.count(), 0)
        self.active()
        self.assertEqual(self.slots(category='illisible'), [str(self.campaign.pk)])
        self.assertEqual(self.slots(city=str(self.city.pk)), [])

    def test_foreign_context_and_missing_right(self):
        stranger = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')
        response = self.promote(user=stranger, headers=ctx_header('USER', stranger.pk))
        self.assertEqual(response.status_code, 404, response.content)
        editor = User.objects.create_user(email='editeur@example.com', password='x', full_name='Éditeur')
        Membership.objects.create(organization=self.ngo, user=editor, role='EDITOR')
        self.assertEqual(self.promote(user=editor).status_code, 403)
        other = make_campaign(self.org.pk, self.owner)
        self.assertEqual(self.promote(other).status_code, 404)
        self.assertEqual(Payment.objects.count(), 0)

    def test_only_a_campaign_that_accepts_donations(self):
        now = timezone.now()
        for fields in ({'status': Campaign.DRAFT}, {'status': Campaign.CLOSED}, {'status': Campaign.SUSPENDED},
                       {'donations_enabled': False}, {'ends_at': now - timedelta(minutes=1)},
                       {'starts_at': now + timedelta(days=1)}):
            response = self.promote(make_campaign(self.ngo.pk, self.ngo_owner, **fields))
            self.assertEqual((response.status_code, response.json()['code']), (409, 'target_not_promotable'), fields)
        self.assertEqual(Payment.objects.count(), 0)

    def test_target_endpoint(self):
        body = self.target().json()
        self.assertEqual(
            (body['type'], body['title'], body['city_id'], body['commune_id'], body['promotable'],
             body['allows_category']),
            ('CAMPAIGN', self.campaign.title, None, None, True, False))


class DeliveryTests(CampaignPromotionBase):
    def test_temporary_unavailability_masks_without_changing_state(self):
        promotion = self.active()
        config = CampaignsSettings.get_solo()
        mine = [str(self.campaign.pk)]
        rows = Campaign.objects.filter(pk=self.campaign.pk)
        for name, break_it, repair in (
            ('pause', lambda: rows.update(donations_enabled=False), lambda: rows.update(donations_enabled=True)),
            ('suspension', lambda: rows.update(status=Campaign.SUSPENDED), lambda: rows.update(status=Campaign.ACTIVE)),
            ('dons coupés', lambda: CampaignsSettings.objects.filter(pk=config.pk).update(donations_enabled=False),
             lambda: CampaignsSettings.objects.filter(pk=config.pk).update(donations_enabled=True)),
            ('rubrique', lambda: features.set_enabled('campaigns', False),
             lambda: features.set_enabled('campaigns', True)),
            ('ouverture', lambda: open_campaign_promotions(False), open_campaign_promotions),
        ):
            break_it()
            self.assertEqual(self.slots(), [], name)
            repair()
            self.assertEqual(self.slots(), mine, name)
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        make_suspended(self.ngo)
        self.assertEqual(self.slots(), [])

    def test_the_number_of_queries_does_not_grow_with_the_promotions(self):
        def queries(expected):
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(len(self.slots()), expected)
            return len(captured)

        self.active()
        one = queries(1)
        for number in range(3):
            self.active(make_campaign(self.ngo.pk, self.ngo_owner, title=f'Campagne numéro {number}'))
        self.assertEqual(queries(4), one)


class EndOfTargetTests(CampaignPromotionBase):
    def assert_stopped_once(self, promotion):
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertEqual(Refund.objects.count(), 0)
        case = ReconciliationCase.objects.get()
        self.assertEqual((case.case_type, case.payment_id), ('PROMOTION_TARGET_ENDED', promotion.payment_id))
        self.assertEqual(Notification.objects.filter(title="Promotion arrêtée").count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='PROMOTION_SUSPENDED').count(), 1)

    def test_closure_by_the_ngo_suspends_for_good_without_refund(self):
        promotion = self.active()
        self.close()
        self.assertEqual(OutboxEvent.objects.get(event_type='campaigns.campaign_closed').payload['campaign_id'],
                         str(self.campaign.pk))
        self.assert_stopped_once(promotion)
        self.assertIn("La campagne promue est clôturée", Notification.objects.get(title="Promotion arrêtée").content)
        redelivered = OutboxDelivery.objects.filter(
            event__event_type='campaigns.campaign_closed', handler='payments.suspend_promotions_on_campaign_closure',
        ).update(status=OutboxDelivery.PENDING, next_attempt_at=timezone.now())
        self.assertEqual(redelivered, 1)
        dispatch_outbox_now()
        self.assert_stopped_once(promotion)

    def test_closure_by_staff(self):
        promotion = self.active()
        staff = User.objects.create_superuser(email='mod@example.com', password='x', full_name='Modération')
        campaigns_services.staff_close(self.campaign.pk, staff)
        dispatch_outbox_now()
        self.assert_stopped_once(promotion)

    def test_a_late_closure_at_term_is_dated_at_the_end_of_the_campaign(self):
        promotion = self.active()
        now = timezone.now()
        Campaign.objects.filter(pk=self.campaign.pk).update(ends_at=now - timedelta(hours=2))
        Promotion.objects.filter(pk=promotion.pk).update(
            starts_at=now - timedelta(days=7), ends_at=now - timedelta(hours=1))
        self.assertEqual(campaigns_services.close_ended()['closed'], 1)
        dispatch_outbox_now()
        self.assert_stopped_once(promotion)

    def test_a_suspended_campaign_that_ends_is_signalled_once_and_stays_suspended(self):
        promotion = self.active()
        staff = User.objects.create_superuser(email='mod@example.com', password='x', full_name='Modération')
        campaigns_services.staff_suspend(self.campaign.pk, staff, 'fraude')
        now = timezone.now()
        Campaign.objects.filter(pk=self.campaign.pk).update(ends_at=now - timedelta(hours=1))
        for _ in range(2):  # la commande repasse : une seule fin signalée
            self.assertEqual(campaigns_services.close_ended()['closed'], 0)
            dispatch_outbox_now()
        self.campaign.refresh_from_db()
        self.assertEqual((self.campaign.status, self.campaign.status_reason), (Campaign.SUSPENDED, 'fraude'))
        self.assertEqual(OutboxEvent.objects.filter(event_type='campaigns.campaign_closed').count(), 1)
        self.assert_stopped_once(promotion)

    def test_staff_cannot_reinstate_while_the_sale_is_switched_off(self):
        promotion = self.active()
        staff = User.objects.create_superuser(email='mod@example.com', password='x', full_name='Modération')
        ps.suspend_promotion(promotion.pk, staff, 'staff')
        open_campaign_promotions(False)
        with self.assertRaises(ps.TargetTypeDisabled):
            ps.reinstate_promotion(promotion.pk, staff)
        open_campaign_promotions()
        self.assertEqual(ps.reinstate_promotion(promotion.pk, staff).status, Promotion.ACTIVE)

    def test_confirmation_after_closure_is_never_served(self):
        response = self.promote()
        self.close()
        for _ in range(2):  # webhook dupliqué : un seul effet
            self.deliver()
            promotion = Promotion.objects.get(pk=response.json()['id'])
            self.assertEqual((promotion.status, promotion.status_reason, promotion.starts_at),
                             (Promotion.SUSPENDED, 'target_unavailable', None))
            self.assertEqual((Refund.objects.count(), ReconciliationCase.objects.count()), (1, 1))

    def test_switched_off_before_the_confirmation_is_never_served(self):
        response = self.promote()
        open_campaign_promotions(False)
        self.deliver()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_unavailable'))
        self.assertEqual(Refund.objects.count(), 1)


class ReplayTests(CampaignPromotionBase):
    KEY = 'campaign-replay-0001'

    def test_replay_never_debits_while_switched_off(self):
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout()):
            first = self.promote(key=self.KEY)
        self.assertEqual(first.status_code, 201, first.content)
        open_campaign_promotions(False)
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout()) as submit:
            response = self.promote(key=self.KEY)
        self.assertEqual((response.status_code, response.json()['id']), (200, first.json()['id']))
        submit.assert_not_called()
        open_campaign_promotions()
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout()) as submit:
            self.promote(key=self.KEY)
        submit.assert_called_once()
        self.assertEqual(Payment.objects.count(), 1)


class CreditTests(CreditBase):
    def setUp(self):
        super().setUp()
        self.pay_and_activate()
        self.campaign = make_campaign(self.org.pk, self.owner)

    def test_no_credit_is_taken_while_switched_off(self):
        response = self.promote(target_type='CAMPAIGN', target_id=str(self.campaign.pk))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_type_disabled'))
        self.assertEqual(Promotion.objects.count(), 0)

    def test_a_plan_credit_funds_a_campaign_and_closure_keeps_it_consumed(self):
        open_campaign_promotions()
        promotion = self.promoted(target_type='CAMPAIGN', target_id=str(self.campaign.pk))
        self.assertEqual((promotion.status, promotion.funding), (Promotion.ACTIVE, 'CREDIT'))
        ps.on_target_ended(Promotion.TARGET_CAMPAIGN, self.campaign.pk)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.SUSPENDED, 'target_ended'))
        self.assertFalse(promotion.credit_uses.filter(released_at__isnull=False).exists())  # pas d'automatisme

"""Crédits de promotion des plans (ECA-03 Q4) : consommation sans paiement, solde calculé sur les droits effectifs,
expiration avec le droit, idempotence, ordre autorisation puis crédit, restitution par le personnel, récapitulatif et
concurrence. Règles 2, 5, 7, 9, 11 et 12."""
import threading
import time
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.test import override_settings
from django.utils import timezone

from apps.catalog.models import Category, City, Commune
from apps.common.exception_handler import CodedAPIException
from apps.common.testing_clock import OrderedClockMixin
from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization, User
from apps.marketplace.models import Offer
from apps.marketplace.tests import make_test_image, owner_kwargs
from apps.marketplace.tests_quotas import FileDatabaseTestCase
from apps.moderation.models import AuditLog, Sanction
from apps.platform_core import quotas
from apps.platform_core.models import OutboxDelivery
from apps.platform_core.testing import dispatch_outbox_now

from . import plans_services, promotions_services, services
from .models import (
    Capability, Entitlement, EntitlementsSettings, FakeProviderEntry, HolderLock, Payment, PaymentsSettings, Product,
    ProductVersion, ProductVersionCapability, Promotion, PromotionCreditUse, PromotionPackage, PromotionPackagePrice,
    PromotionsSettings, Purchase, Refund,
)
from .providers.fake import deliver_entry
from .tests_plans import PlanBase
from .tests_support import ctx_header, msisdn

PROMOTIONS = '/api/v1/promotions/'
SPONSORED = '/api/v1/promotions/sponsored/'
SUMMARY = '/api/v1/entitlements/summary/'
CAP = 'CAP-PROMO-CREDIT'
ORG = 'ORGANIZATION'
LOCMEM = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'promo-credit'},
    'shared': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'promo-credit-shared'},
}


def credit_line(product):
    return ProductVersionCapability.objects.filter(version__product__code=product, capability__code=CAP)


def set_cost(value, code='BOOST_7_DEMO'):
    PromotionPackage.objects.filter(code=code).update(credit_cost=value)


class CreditBase(PlanBase):
    """Contexte : l'organisation de `owner`, avec des offres à elle."""

    def setUp(self):
        super().setUp()
        self.offers = [self.org_offer() for _ in range(4)]

    def org_offer(self):
        return self.make_offer(seller_context_type=ORG, seller_context_id=self.org.pk, created_by=self.owner)

    def promote(self, offer=None, *, funding='CREDIT', key=None, user=None, headers=None, package='BOOST_7_DEMO',
                currency='USD', **extra):
        body = {'target_type': 'OFFER', 'target_id': str((offer or self.offers[0]).pk), 'package_code': package,
                'currency': currency}
        if funding is not None:
            body['funding'] = funding
        body.update(extra)
        return self.client_for(user or self.owner).post(
            PROMOTIONS, body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key(),
            **(self.org_headers() if headers is None else headers))

    def promoted(self, offer=None, **kwargs):
        response = self.promote(offer, **kwargs)
        self.assertEqual(response.status_code, 201, response.content)
        return Promotion.objects.get(pk=response.json()['id'])

    def entitlement(self, product='PLAN_PRO_DEMO'):
        return Entitlement.objects.get(holder_type=ORG, holder_id=self.org.pk, purchase__product_code=product)

    def credits(self, user=None, headers=None):
        body = self.client_for(user or self.owner).get(
            SUMMARY, **(self.org_headers() if headers is None else headers)).json()
        return {c['code']: c for c in body['capabilities']}[CAP]

    def assert_denied(self, response, *, limit, used):
        self.assertEqual(response.status_code, 403, response.content)
        body = response.json()
        self.assertEqual(body['code'], 'DENY_ENTITLEMENT')
        self.assertEqual(
            {k: body['entitlement'][k] for k in ('capability', 'reason', 'limit', 'used')},
            {'capability': CAP, 'reason': 'limit_reached', 'limit': limit, 'used': used})

    def two_rights_of_one_credit(self):
        """Pro et Premium avec un crédit chacun ; Pro expire le premier."""
        for product in ('PLAN_PRO_DEMO', 'PLAN_PREMIUM_DEMO'):
            credit_line(product).update(limit_int=1)
        self.pay_and_activate()
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        pro, premium = self.entitlement(), self.entitlement('PLAN_PREMIUM_DEMO')
        Entitlement.objects.filter(pk=pro.pk).update(expires_at=timezone.now() + timedelta(days=5))
        return pro, premium

    def moderator(self):
        staff = User.objects.create_user(email='staff@example.com', password='x', full_name='Personnel', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='change_promotion'))
        return User.objects.get(pk=staff.pk)


class ConsumptionTests(CreditBase):
    def test_a_credit_activates_the_promotion_without_any_payment_nor_provider_call(self):
        self.pay_and_activate()
        payments, entries = Payment.objects.count(), FakeProviderEntry.objects.count()
        forbidden = AssertionError('aucun paiement pour une promotion à crédit')
        with mock.patch.object(services, 'create_payment', side_effect=forbidden), \
                mock.patch.object(services, 'precheck_payment', side_effect=forbidden):
            response = self.promote()
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(
            (body['status'], body['funding'], body['payment'], body['price_paid'], body['currency']),
            ('ACTIVE', 'CREDIT', None, '0.00', 'USD'))
        promotion = Promotion.objects.get()
        self.assertIsNone(promotion.payment_id)
        self.assertEqual(promotion.price_paid, Decimal('0.00'))
        self.assertEqual(promotion.ends_at - promotion.starts_at, timedelta(days=7))
        self.assertEqual((Payment.objects.count(), FakeProviderEntry.objects.count()), (payments, entries))
        use = PromotionCreditUse.objects.get()
        self.assertEqual((use.promotion_id, use.entitlement_id, use.amount, use.released_at),
                         (promotion.pk, self.entitlement().pk, 1, None))
        slot = self.client.get(SPONSORED).json()['results'][0]
        self.assertEqual((slot['sponsored'], slot['label'], slot['promotion_id']), (True, 'Sponsorisé', str(promotion.pk)))
        read = self.client_for(self.owner).get(f'{PROMOTIONS}{promotion.pk}/').json()
        self.assertEqual((read['status'], read['funding'], read['payment']), ('ACTIVE', 'CREDIT', None))

    def test_credit_use_is_audited_without_personal_data(self):
        self.pay_and_activate()
        promotion = self.promoted()
        entry = AuditLog.objects.get(action='PROMOTION_CREDIT_USED')
        self.assertEqual(
            entry.details, f'promotion={promotion.pk}; entitlement={self.entitlement().pk}; amount=1; remaining=1')
        self.assertEqual(str(entry.actor_id), str(self.owner.pk))
        for action in ('PROMOTION_CREATED', 'PROMOTION_ACTIVATED'):
            self.assertIn('funding=CREDIT', AuditLog.objects.get(action=action, target_id=promotion.pk).details)
        for log in AuditLog.objects.filter(action__startswith='PROMOTION_'):
            for secret in ('owner@example.com', 'Propriétaire', '+243'):
                self.assertNotIn(secret, log.details)

    def test_the_payment_block_is_ignored_and_an_amount_is_still_refused(self):
        self.pay_and_activate()
        ignored = self.promote(self.offers[0], payment={'method': 'N_IMPORTE', 'msisdn': 'abc'})
        self.assertEqual(ignored.status_code, 201, ignored.content)
        refused = self.promote(self.offers[1], price='0')
        self.assertEqual((refused.status_code, refused.json()['code']), (400, 'amount_not_accepted'))
        self.assertEqual(PromotionCreditUse.objects.count(), 1)

    def test_default_funding_stays_a_payment_and_consumes_no_credit(self):
        self.pay_and_activate()
        response = self.promote(funding=None, payment={'method': 'MPESA', 'msisdn': msisdn('0001')})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual((response.json()['funding'], response.json()['status'], response.json()['price_paid']),
                         ('PAYMENT', 'PENDING_PAYMENT', '3.00'))
        self.assertEqual(PromotionCreditUse.objects.count(), 0)

    def test_unknown_funding_is_rejected(self):
        for value in ('GIFT', '', ['CREDIT']):
            response = self.promote(funding=value)
            self.assertEqual(response.status_code, 400, value)
            self.assertEqual(list(response.json()), ['funding'])  # format des erreurs de champ
        self.assertEqual(Promotion.objects.count(), 0)

    def test_without_a_plan_there_is_no_credit(self):
        response = self.promote()
        self.assert_denied(response, limit=0, used=0)
        self.assertIs(response.json()['entitlement']['upgrade_available'], True)
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))

    def test_the_included_credits_are_exactly_those_of_the_plan(self):
        self.pay_and_activate()
        self.promoted(self.offers[0])
        self.promoted(self.offers[1])
        self.assert_denied(self.promote(self.offers[2]), limit=2, used=2)
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (2, 2))

    def test_a_pending_purchase_gives_no_credit(self):
        self.assertEqual(self.buy().status_code, 201)  # paiement non confirmé
        self.assert_denied(self.promote(), limit=0, used=0)

    def test_the_formula_without_credit_cost_is_not_creditable_but_still_sold(self):
        self.pay_and_activate()
        for value in (None, 0):  # 0 saisi hors validation : jamais une promotion offerte
            set_cost(value)
            response = self.promote()
            self.assertEqual((response.status_code, response.json()['code']), (409, 'package_not_creditable'))
            self.assertTrue(response.json()['detail'])
        self.assertEqual(Promotion.objects.count(), 0)
        paid = self.promote(funding='PAYMENT', payment={'method': 'MPESA', 'msisdn': msisdn('0001')})
        self.assertEqual(paid.status_code, 201, paid.content)

    def test_a_zero_credit_cost_is_refused_by_the_model(self):
        package = PromotionPackage.objects.get(code='BOOST_7_DEMO')
        package.credit_cost = 0
        with self.assertRaises(ValidationError):
            package.full_clean()

    def test_the_cost_is_configurable(self):
        self.pay_and_activate()
        set_cost(2)
        self.promoted(self.offers[0])
        self.assertEqual(PromotionCreditUse.objects.get().amount, 2)
        self.assert_denied(self.promote(self.offers[1]), limit=2, used=2)

    def test_packages_expose_the_credit_cost(self):
        set_cost(None, 'BOOST_30_DEMO')
        packages = {p['code']: p for p in self.client.get(f'{PROMOTIONS}packages/').json()['results']}
        self.assertEqual((packages['BOOST_7_DEMO']['credit_cost'], packages['BOOST_30_DEMO']['credit_cost']), (1, None))

    def test_a_credit_needs_no_money_price_but_an_offered_formula(self):
        self.pay_and_activate()
        PromotionPackagePrice.objects.filter(package__code='BOOST_7_DEMO').delete()
        self.assertEqual(self.promote(self.offers[0]).status_code, 201)
        PromotionPackage.objects.filter(code='BOOST_7_DEMO').update(is_active=False)
        response = self.promote(self.offers[1])
        self.assertEqual((response.status_code, response.json()['code']), (409, 'package_not_purchasable'))
        PromotionPackage.objects.filter(code='BOOST_7_DEMO').update(is_active=True)
        with override_settings(DJANGO_ENV='production'):  # formule de démonstration
            self.assertEqual(self.promote(self.offers[1]).json()['code'], 'package_not_purchasable')

    def test_switches(self):
        """L'interrupteur des promotions coupe aussi le crédit ; celui des paiements ne le concerne pas."""
        self.pay_and_activate()
        PaymentsSettings.objects.update(payments_enabled=False)
        self.assertEqual(self.promote(self.offers[0]).status_code, 201)
        settings_row = PromotionsSettings.get_solo()
        settings_row.promotions_enabled = False
        settings_row.save()
        response = self.promote(self.offers[1])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(PromotionCreditUse.objects.count(), 1)

    def test_turning_quota_enforcement_off_never_gives_free_promotions(self):
        EntitlementsSettings.objects.update_or_create(
            pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False})
        self.assert_denied(self.promote(), limit=0, used=0)
        self.assertIs(self.credits()['enforced'], True)

    @override_settings(CACHES=LOCMEM)
    def test_a_refusal_is_audited_once_although_the_transaction_is_rolled_back(self):
        cache.clear()
        self.promote(self.offers[0])
        self.promote(self.offers[1])
        entry = AuditLog.objects.get(action='ENTITLEMENT_LIMIT_REACHED')
        self.assertEqual(entry.details, f'capability={CAP}; limit=0; used=0; operation=create_promotion')


class IdempotencyTests(CreditBase):
    def test_a_replay_never_takes_a_second_credit(self):
        self.pay_and_activate()
        key = self.key()
        first = self.promote(key=key)
        second = self.promote(key=key)
        self.assertEqual((first.status_code, second.status_code, second['Idempotent-Replayed']), (201, 200, 'true'))
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.assertEqual((second.json()['status'], second.json()['payment']), ('ACTIVE', None))
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (1, 1))

    def test_a_replay_still_answers_once_the_credits_are_gone(self):
        self.pay_and_activate()
        key = self.key()
        self.promote(self.offers[0], key=key)
        self.promoted(self.offers[1])
        self.assertEqual(self.promote(self.offers[0], key=key).status_code, 200)

    def test_a_key_cannot_switch_the_funding_mode(self):
        self.pay_and_activate()
        key, other = self.key(), self.key()
        payment = {'method': 'MPESA', 'msisdn': msisdn('0001')}
        self.assertEqual(self.promote(self.offers[0], key=key).status_code, 201)
        conflict = self.promote(self.offers[0], key=key, funding='PAYMENT', payment=payment)
        self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'idempotency_conflict'))
        self.assertEqual(self.promote(self.offers[1], key=other, funding='PAYMENT', payment=payment).status_code, 201)
        conflict = self.promote(self.offers[1], key=other)
        self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'idempotency_conflict'))
        self.assertEqual(PromotionCreditUse.objects.count(), 1)

    def test_the_idempotency_key_stays_mandatory(self):
        self.pay_and_activate()
        response = self.client_for(self.owner).post(
            PROMOTIONS, {'funding': 'CREDIT'}, format='json', **self.org_headers())
        self.assertEqual(response.json()['code'], 'idempotency_key_required')

    def test_an_open_promotion_on_the_target_takes_no_credit(self):
        self.pay_and_activate()
        first = self.promoted()
        response = self.promote()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'promotion_already_open'))
        self.assertEqual(response.json()['promotion_id'], str(first.pk))
        self.assertEqual(PromotionCreditUse.objects.count(), 1)


class AuthorizationTests(CreditBase):
    def test_permission_is_refused_before_any_credit_answer(self):
        """Aucun plan : un acteur sans permission ne doit pas apprendre l'état des crédits (règle 2)."""
        for role in ('EDITOR', 'ADMIN', 'ANALYST'):
            response = self.promote(user=self.member(role))
            self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'), role)
            self.assertNotIn('entitlement', response.json())

    def test_a_plan_gives_no_permission(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        response = self.promote(user=self.member('EDITOR'))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
        self.assertEqual(PromotionCreditUse.objects.count(), 0)

    def test_the_credits_of_the_organization_serve_only_its_own_context(self):
        self.pay_and_activate()
        mine = self.make_offer(owner=self.owner)
        self.assert_denied(self.promote(mine, headers={}), limit=0, used=0)
        self.assertEqual(self.promote(self.offers[0], headers={}).status_code, 404)  # offre d'un autre contexte
        self.assertEqual(self.promote(mine).status_code, 404)

    def _between_checks_and_write(self, change):
        real = plans_services.holder_lock

        def lock_after_change(*args):
            change()
            return real(*args)

        return mock.patch.object(plans_services, 'holder_lock', side_effect=lock_after_change)

    def test_a_role_lost_before_the_write_takes_no_credit(self):
        self.pay_and_activate()

        def demote():
            Membership.objects.filter(organization=self.org, user=self.owner).update(role='EDITOR')

        with self._between_checks_and_write(demote):
            response = self.promote()
        self.assertIn(response.status_code, (403, 404), response.content)
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))

    def test_a_target_withdrawn_before_the_write_takes_no_credit(self):
        self.pay_and_activate()

        def pause():
            Offer.objects.filter(pk=self.offers[0].pk).update(is_active=False, status=Offer.STATUS_PAUSED)

        with self._between_checks_and_write(pause):
            response = self.promote()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_not_promotable'))
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))


class EntitlementLifecycleTests(OrderedClockMixin, CreditBase):
    def test_unused_credits_expire_with_the_right_and_the_running_promotion_stays(self):
        self.pay_and_activate()
        promotion = self.promoted()
        later = timezone.now() + timedelta(days=1)
        Entitlement.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assert_denied(self.promote(self.offers[1]), limit=0, used=0)
        plans_services.expire_entitlements()
        self.assert_denied(self.promote(self.offers[1]), limit=0, used=0)
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        self.assertTrue(promotions_services.is_promotion_serving(promotion.pk, now=later))
        self.assertEqual(promotions_services.expire_promotions(now=promotion.ends_at), 1)
        self.assertIsNone(PromotionCreditUse.objects.get().released_at)

    def test_a_renewal_brings_its_own_credits_when_it_starts_and_nothing_is_carried_over(self):
        self.pay_and_activate()
        first = Entitlement.objects.get()
        self.pay_and_activate()  # renouvellement : commence à la fin du premier
        self.assertEqual(Entitlement.objects.filter(status=Entitlement.ACTIVE).count(), 2)
        self.assertEqual(self.credits()['limit'], 2)
        self.promoted(self.offers[0])  # 1 crédit sur 2 laissé inutilisé
        shift = timedelta(days=31)
        for ent in Entitlement.objects.all():
            Entitlement.objects.filter(pk=ent.pk).update(
                starts_at=ent.starts_at - shift, expires_at=ent.expires_at - shift)
        allowance = plans_services.credit_allowance(ORG, self.org.pk)
        self.assertEqual((allowance.granted, allowance.used, len(allowance.lots)), (2, 0, 1))
        self.assertNotEqual(allowance.lots[0].entitlement.pk, first.pk)

    def test_the_credit_is_taken_from_the_right_that_expires_first(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        self.pay_and_activate()
        premium, pro = self.entitlement('PLAN_PREMIUM_DEMO'), self.entitlement()
        Entitlement.objects.filter(pk=pro.pk).update(expires_at=timezone.now() + timedelta(days=5))
        self.assertEqual((self.credits()['limit'], self.credits()['remaining']), (7, 7))
        for offer in self.offers[:3]:
            self.promoted(offer)
        taken = list(PromotionCreditUse.objects.order_by('created_at').values_list('entitlement_id', flat=True))
        self.assertEqual(taken, [pro.pk, pro.pk, premium.pk])
        self.assertEqual((self.credits()['used'], self.credits()['remaining']), (3, 4))

    def test_a_formula_is_spread_over_several_rights_earliest_first(self):
        """Plan §4.3 : la SOMME des droits effectifs compte ; ce qui est affiché disponible est consommable."""
        pro, premium = self.two_rights_of_one_credit()
        set_cost(2)
        self.assertEqual(self.credits()['remaining'], 2)
        promotion = self.promoted()
        self.assertEqual(
            sorted(PromotionCreditUse.objects.values_list('promotion_id', 'entitlement_id', 'amount')),
            sorted([(promotion.pk, pro.pk, 1), (promotion.pk, premium.pk, 1)]))
        self.assertEqual((self.credits()['used'], self.credits()['remaining']), (2, 0))
        self.assertEqual(
            sorted(AuditLog.objects.filter(action='PROMOTION_CREDIT_USED').values_list('details', flat=True)),
            sorted(f'promotion={promotion.pk}; entitlement={ent.pk}; amount=1; remaining=0' for ent in (pro, premium)))
        self.assert_denied(self.promote(self.offers[1]), limit=2, used=2)

    def test_the_earliest_right_is_emptied_before_the_next_one(self):
        self.pay_and_activate()
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        pro, premium = self.entitlement(), self.entitlement('PLAN_PREMIUM_DEMO')
        Entitlement.objects.filter(pk=pro.pk).update(expires_at=timezone.now() + timedelta(days=5))
        set_cost(3)  # Pro en a 2, le troisième vient de Premium
        self.promoted()
        self.assertEqual(dict(PromotionCreditUse.objects.values_list('entitlement_id', 'amount')),
                         {pro.pk: 2, premium.pk: 1})
        details = AuditLog.objects.filter(action='PROMOTION_CREDIT_USED').values_list('details', flat=True)
        for right, amount in ((pro, 2), (premium, 1)):
            self.assertEqual(
                [d.split('; ')[2] for d in details if f'entitlement={right.pk}' in d], [f'amount={amount}'])
        self.assertEqual(self.credits()['remaining'], 4)

    def test_an_insufficient_total_takes_nothing_from_any_right(self):
        self.two_rights_of_one_credit()
        set_cost(3)
        self.assert_denied(self.promote(), limit=2, used=0)
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))

    def test_a_spread_promotion_is_replayed_without_a_second_debit(self):
        self.two_rights_of_one_credit()
        set_cost(2)
        key = self.key()
        first, second = self.promote(key=key), self.promote(key=key)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (1, 2))

    def test_a_failure_on_the_second_line_writes_nothing_at_all(self):
        self.two_rights_of_one_credit()
        set_cost(2)
        real_save, saved = PromotionCreditUse.save, []

        def failing_save(use, *args, **kwargs):
            if saved:
                raise RuntimeError('panne à la deuxième ligne')
            saved.append(use)
            return real_save(use, *args, **kwargs)

        key = self.key()
        with mock.patch.object(PromotionCreditUse, 'save', failing_save), self.assertRaises(RuntimeError):
            self.promote(key=key)
        self.assertEqual(len(saved), 1)  # la première ligne avait bien été écrite avant la panne
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))
        self.assertFalse(AuditLog.objects.filter(action__startswith='PROMOTION_').exists())
        self.assertEqual(self.credits()['remaining'], 2)
        self.assertEqual(self.promote(key=key).status_code, 201)  # nouvelle tentative, même clé

    def test_a_right_takes_part_once_in_a_promotion(self):
        self.pay_and_activate()
        self.promoted()
        use = PromotionCreditUse.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromotionCreditUse.objects.create(promotion=use.promotion, entitlement=use.entitlement, amount=1)

    def test_an_unlimited_credit_line(self):
        credit_line('PLAN_PRO_DEMO').update(limit_int=None, unlimited=True)
        self.pay_and_activate()
        for offer in self.offers:
            self.promoted(offer)
        credits = self.credits()
        self.assertEqual(
            (credits['limit'], credits['unlimited'], credits['used'], credits['remaining'], credits['over_limit']),
            (None, True, 4, None, False))
        self.assertTrue(AuditLog.objects.filter(
            action='PROMOTION_CREDIT_USED', details__endswith='remaining=unlimited').exists())

    def test_a_badly_configured_line_gives_no_credit(self):
        """Échec fermé, à l'inverse des quotas de stock : sinon des promotions gratuites sans limite."""
        credit_line('PLAN_PRO_DEMO').update(limit_int=None, unlimited=False)
        self.pay_and_activate()
        with mock.patch.object(plans_services, '_REPORTED_CONFIGURATION_ERRORS', set()), \
                self.assertLogs('apps.payments.plans_services', level='ERROR'):
            self.assert_denied(self.promote(), limit=0, used=0)

    def test_a_disabled_capability_or_free_credits_give_nothing(self):
        credit_line('FREE').update(limit_int=3)  # sans période, le socle gratuit ne donne aucun crédit
        self.assert_denied(self.promote(), limit=0, used=0)
        self.pay_and_activate()
        Capability.objects.filter(code=CAP).update(is_active=False)
        self.assert_denied(self.promote(), limit=0, used=0)


def purchase_refund_id(purchase):
    return Refund.objects.get(payment_id=purchase.payment_id).pk


class PlanRefundTests(CreditBase):
    """ECA-03-R1 : le remboursement total d'un plan suspend les promotions financées par ses crédits."""

    def refund(self, purchase, amount=None):
        refund = services.request_refund(
            purchase.payment_id, str(amount or purchase.price_paid), 'goodwill', source='SYSTEM',
            requested_by_id=self.owner.pk, idempotency_key=f'credit-refund-{self.key()}')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        self.deliver_all()

    def state(self, promotion):
        promotion.refresh_from_db()
        return promotion.status, promotion.status_reason

    def suspensions(self, promotion):
        return list(AuditLog.objects.filter(
            action='PROMOTION_SUSPENDED', target_id=promotion.pk).values_list('details', flat=True))

    def replay(self, purchase):
        promotions_services.on_plan_refunded({
            'purpose_type': 'plan', 'purpose_id': str(purchase.pk), 'refund_status': 'REFUNDED', 'is_full': True})

    def assert_not_reinstatable(self, promotion):
        with self.assertRaises(CodedAPIException) as caught:
            promotions_services.reinstate_promotion(promotion.pk, self.moderator())
        self.assertEqual(caught.exception.get_codes(), 'promotion_not_reinstatable')

    def test_a_full_refund_suspends_the_promotion_and_returns_no_credit(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        self.refund(purchase)
        self.assertEqual(Entitlement.objects.get().status, Entitlement.SUSPENDED)
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded'))
        self.assertIsNotNone(promotion.suspended_at)
        refund_id = purchase_refund_id(purchase)
        self.assertEqual(
            self.suspensions(promotion), [f'reason=plan_refunded; purchase={purchase.pk}; refund={refund_id}'])
        self.assertEqual(self.client.get(SPONSORED).json()['results'], [])
        self.assertIsNone(PromotionCreditUse.objects.get().released_at)
        self.assert_denied(self.promote(self.offers[1]), limit=0, used=0)
        read = self.client_for(self.owner).get(f'{PROMOTIONS}{promotion.pk}/').json()
        self.assertEqual((read['status'], read['status_reason']), ('SUSPENDED', 'plan_refunded'))

    def test_a_replay_changes_nothing(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        self.refund(purchase)
        promotion.refresh_from_db()
        first = promotion.suspended_at
        self.replay(purchase)
        promotion.refresh_from_db()
        self.assertEqual(promotion.suspended_at, first)
        self.assertEqual(len(self.suspensions(promotion)), 1)

    def test_a_partial_refund_changes_nothing_until_the_total_is_reached(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        self.refund(purchase, Decimal('1.00'))
        self.assertEqual(self.state(promotion), ('ACTIVE', ''))
        self.assertEqual(self.entitlement().status, Entitlement.ACTIVE)
        self.refund(purchase, purchase.price_paid - Decimal('1.00'))
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded'))

    def test_other_rights_and_paid_promotions_are_not_touched(self):
        pro, premium = self.two_rights_of_one_credit()
        from_pro = self.promoted(self.offers[0])
        from_premium = self.promoted(self.offers[1])
        paid = self.promoted(self.offers[2], funding=None, payment={'method': 'MPESA', 'msisdn': msisdn('0001')})
        self.deliver_all()
        self.refund(pro.purchase)
        self.assertEqual(self.state(from_pro), ('SUSPENDED', 'plan_refunded'))
        self.assertEqual(self.state(from_premium), ('ACTIVE', ''))
        self.assertEqual(self.state(paid), ('ACTIVE', ''))

    def test_a_promotion_partly_financed_by_the_refunded_right_is_suspended(self):
        set_cost(2)
        pro, premium = self.two_rights_of_one_credit()
        promotion = self.promoted()
        self.refund(premium.purchase)  # le droit qui n'a fourni qu'une partie, et expire en dernier
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded'))
        self.assertEqual(len(self.suspensions(promotion)), 1)
        self.assertFalse(PromotionCreditUse.objects.filter(released_at__isnull=False).exists())

    def test_finished_promotions_are_not_touched(self):
        credit_line('PLAN_PRO_DEMO').update(limit_int=3)
        purchase = self.pay_and_activate()
        expired, elapsed, cancelled = (self.promoted(offer) for offer in self.offers[:3])
        past = timezone.now() - timedelta(minutes=1)
        Promotion.objects.filter(pk=expired.pk).update(status=Promotion.EXPIRED, status_reason='period_elapsed')
        Promotion.objects.filter(pk=elapsed.pk).update(ends_at=past)  # échue, commande pas encore passée
        Promotion.objects.filter(pk=cancelled.pk).update(status=Promotion.CANCELLED, status_reason='payment_closed')
        self.refund(purchase)
        self.assertEqual(self.state(expired), ('EXPIRED', 'period_elapsed'))
        self.assertEqual(self.state(elapsed), ('ACTIVE', ''))
        self.assertEqual(self.state(cancelled), ('CANCELLED', 'payment_closed'))

    def test_a_running_promotion_of_an_expired_right_is_suspended_too(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        Entitlement.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        plans_services.expire_entitlements()
        self.refund(purchase)
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded'))

    def test_the_staff_cannot_reinstate_it_and_it_no_longer_blocks_its_target(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        self.refund(purchase)
        self.assert_not_reinstatable(promotion)
        again = self.promote(self.offers[0], funding=None, payment={'method': 'MPESA', 'msisdn': msisdn('0001')})
        self.assertEqual(again.status_code, 201, again.content)

    def test_a_promotion_already_suspended_by_the_staff_cannot_come_back_after_the_refund(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        promotions_services.suspend_promotion(promotion.pk, self.moderator(), 'content')
        promotion.refresh_from_db()
        first = promotion.suspended_at
        self.refund(purchase)
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded_held'))
        self.assertEqual(promotion.suspended_at, first)
        self.assertTrue(any(
            d.startswith('reason=plan_refunded_held; ') and d.endswith('; previous_reason=content')
            for d in self.suspensions(promotion)))
        with self.assertRaises(CodedAPIException) as caught:
            promotions_services.reinstate_promotion(promotion.pk, User.objects.get(email='staff@example.com'))
        self.assertEqual(caught.exception.get_codes(), 'promotion_not_reinstatable')
        again = self.promote(self.offers[0], funding=None, payment={'method': 'MPESA', 'msisdn': msisdn('0001')})
        self.assertEqual((again.status_code, again.json()['code']), (409, 'promotion_already_open'))
        self.replay(purchase)
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded_held'))

    def test_the_staff_reason_is_a_short_code_and_never_a_system_one(self):
        self.pay_and_activate()
        promotion = self.promoted()
        staff = self.moderator()
        for value in ('plan_refunded', 'plan_refunded_held', 'refunded', 'period_elapsed', 'Texte libre', 'x' * 31):
            with self.assertRaises(CodedAPIException) as caught:
                promotions_services.suspend_promotion(promotion.pk, staff, value)
            self.assertEqual(caught.exception.status_code, 400, value)
        self.assertEqual(self.state(promotion), ('ACTIVE', ''))

    def test_a_refund_handled_before_the_activation_opens_no_right_nor_credit(self):
        response = self.buy()
        for entry in FakeProviderEntry.objects.all():
            deliver_entry(entry)
        activation = OutboxDelivery.objects.filter(handler='payments.activate_plan_on_payment')
        activation.update(next_attempt_at=timezone.now() + timedelta(hours=1))  # reprise tardive
        dispatch_outbox_now()
        purchase = Purchase.objects.get(pk=response.json()['id'])
        self.refund(purchase)
        self.assertEqual(self.entitlement().status, Entitlement.PENDING)
        activation.update(next_attempt_at=timezone.now())
        dispatch_outbox_now()
        entitlement = self.entitlement()
        self.assertEqual((entitlement.status, entitlement.status_reason), ('SUSPENDED', 'refunded'))
        self.assertEqual(Purchase.objects.get(pk=purchase.pk).status, Purchase.COMPLETED)
        self.assert_denied(self.promote(), limit=0, used=0)

    def test_a_failure_on_the_promotions_keeps_the_right_and_the_retry_applies_both(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        with mock.patch.object(promotions_services, 'on_plan_refunded', side_effect=RuntimeError('panne')), \
                self.assertLogs('apps.platform_core', level='ERROR'):
            self.refund(purchase)
        self.assertEqual(self.entitlement().status, Entitlement.ACTIVE)
        self.assertEqual(self.state(promotion), ('ACTIVE', ''))
        OutboxDelivery.objects.filter(status=OutboxDelivery.PENDING).update(next_attempt_at=timezone.now())
        dispatch_outbox_now()
        self.assertEqual(self.entitlement().status, Entitlement.SUSPENDED)
        self.assertEqual(self.state(promotion), ('SUSPENDED', 'plan_refunded'))


class StaffReleaseTests(CreditBase):
    def setUp(self):
        super().setUp()
        self.pay_and_activate()
        self.promotion = self.promoted()
        self.staff = self.moderator()

    def release(self, **kwargs):
        return promotions_services.release_credit(self.promotion, actor=kwargs.pop('actor', self.staff), **kwargs)

    def refused(self, code, **kwargs):
        with self.assertRaises(CodedAPIException) as raised:
            self.release(**kwargs)
        self.assertEqual(raised.exception.get_codes(), code)

    def suspend(self):
        promotions_services.suspend_promotion(self.promotion.pk, self.staff, 'platform_bug')

    def test_suspension_and_end_of_period_return_nothing(self):
        self.suspend()
        self.assertEqual(self.credits()['used'], 1)
        promotions_services.expire_promotions(now=self.promotion.ends_at)
        self.assertEqual(self.credits()['used'], 1)

    def test_release_is_reserved_to_the_staff(self):
        self.suspend()
        for actor in (self.owner, None):
            self.refused('DENY_PERMISSION', actor=actor)
        self.assertIsNone(PromotionCreditUse.objects.get().released_at)

    def test_a_running_promotion_keeps_its_credit(self):
        self.refused('promotion_still_active')

    def test_release_is_journaled_once_and_the_promotion_cannot_come_back(self):
        self.suspend()
        [use] = self.release(reason_code='platform_bug')
        self.assertIsNotNone(use.released_at)
        self.assertEqual((self.credits()['used'], self.credits()['remaining']), (0, 2))
        entry = AuditLog.objects.get(action='PROMOTION_CREDIT_RELEASED')
        self.assertEqual(entry.details, f'promotion={self.promotion.pk}; entitlement={use.entitlement_id}; '
                                        'amount=1; remaining=2; reason_code=platform_bug')
        self.assertEqual(str(entry.actor_id), str(self.staff.pk))
        self.refused('credit_already_released')
        with self.assertRaises(CodedAPIException) as raised:
            promotions_services.reinstate_promotion(self.promotion.pk, self.staff)
        self.assertEqual(raised.exception.get_codes(), 'promotion_not_reinstatable')
        self.promoted(self.offers[0])  # la promotion morte ne bloque plus sa cible
        self.assertEqual(self.credits()['used'], 1)

    def test_a_suspended_promotion_with_its_credit_still_blocks_its_target(self):
        self.suspend()
        self.assertEqual(self.promote().json()['code'], 'promotion_already_open')

    def test_nothing_to_return_once_the_right_is_gone(self):
        self.suspend()
        Entitlement.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.refused('credit_expired')

    def test_an_expired_promotion_gives_nothing_back(self):
        self.suspend()
        later = self.promotion.ends_at + timedelta(seconds=1)
        with mock.patch.object(timezone, 'now', return_value=later):
            Entitlement.objects.update(expires_at=later + timedelta(days=1))  # le droit, lui, court encore
            self.refused('promotion_expired')  # période écoulée, commande d'échéance pas encore passée
            promotions_services.expire_promotions()
            self.refused('promotion_expired')
        Promotion.objects.filter(pk=self.promotion.pk).update(ends_at=timezone.now() + timedelta(days=1))
        self.refused('promotion_expired')  # statut EXPIRED seul
        self.assertIsNone(PromotionCreditUse.objects.get().released_at)

    def test_only_a_short_code_as_reason(self):
        self.suspend()
        for value in ('Appel de Jean, +243810000000', 'platform_bug\n', 'x' * 31):
            self.refused({'reason_code': ['invalid']}, reason_code=value)
        self.assertFalse(AuditLog.objects.filter(action='PROMOTION_CREDIT_RELEASED').exists())

    def test_a_paid_promotion_has_no_credit_to_release(self):
        self.promotion = self.promoted(
            self.offers[1], funding='PAYMENT', payment={'method': 'MPESA', 'msisdn': msisdn('0001')})
        self.refused('no_credit_to_release')


class SpreadReleaseTests(CreditBase):
    def setUp(self):
        super().setUp()
        self.pro, self.premium = self.two_rights_of_one_credit()
        set_cost(2)
        self.promotion = self.promoted()
        self.staff = self.moderator()
        promotions_services.suspend_promotion(self.promotion.pk, self.staff, 'platform_bug')

    def release(self):
        return promotions_services.release_credit(self.promotion, actor=self.staff, reason_code='platform_bug')

    def released_rights(self):
        return set(PromotionCreditUse.objects.filter(released_at__isnull=False).values_list(
            'entitlement_id', flat=True))

    def assert_already_released(self):
        with self.assertRaises(CodedAPIException) as raised:
            self.release()
        self.assertEqual(raised.exception.get_codes(), 'credit_already_released')

    def test_every_line_is_returned_at_once(self):
        self.assertEqual([use.entitlement_id for use in self.release()], [self.pro.pk, self.premium.pk])
        self.assertEqual(self.released_rights(), {self.pro.pk, self.premium.pk})
        self.assertEqual((self.credits()['used'], self.credits()['remaining']), (0, 2))
        self.assertEqual(AuditLog.objects.filter(action='PROMOTION_CREDIT_RELEASED').count(), 2)
        self.assert_already_released()
        again = self.promoted(self.offers[0])  # cible libérée, crédits réutilisables
        self.assertEqual(again.credit_uses.count(), 2)

    def test_only_the_lines_of_a_still_active_right_are_returned(self):
        Entitlement.objects.filter(pk=self.pro.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual([use.entitlement_id for use in self.release()], [self.premium.pk])
        self.assertEqual(self.released_rights(), {self.premium.pk})
        self.assertEqual(AuditLog.objects.filter(action='PROMOTION_CREDIT_RELEASED').count(), 1)
        self.assert_already_released()
        with self.assertRaises(CodedAPIException):  # une seule ligne rendue suffit à interdire la reprise
            promotions_services.reinstate_promotion(self.promotion.pk, self.staff)
        # La cible est libérée : seul le crédit manque désormais (la formule en coûte 2, Premium en a 1).
        self.assert_denied(self.promote(), limit=1, used=0)

    def test_a_suspended_right_gives_nothing_back(self):
        """Droit encore dans sa période mais suspendu (remboursement du plan) : son crédit a disparu avec lui."""
        Entitlement.objects.filter(pk__in=[self.pro.pk, self.premium.pk]).update(status=Entitlement.SUSPENDED)
        with self.assertRaises(CodedAPIException) as raised:
            self.release()
        self.assertEqual(raised.exception.get_codes(), 'credit_expired')
        self.assertEqual(self.released_rights(), set())
        Entitlement.objects.filter(pk=self.premium.pk).update(status=Entitlement.ACTIVE)
        self.assertEqual([use.entitlement_id for use in self.release()], [self.premium.pk])
        self.assertEqual(self.released_rights(), {self.premium.pk})


class SuspendedPaidPromotionTests(CreditBase):
    def test_a_suspended_paid_promotion_still_blocks_its_target(self):
        self.pay_and_activate()
        payment = {'method': 'MPESA', 'msisdn': msisdn('0001')}
        promotion = self.promoted(funding='PAYMENT', payment=payment)
        self.deliver_all()
        promotions_services.suspend_promotion(promotion.pk, self.moderator(), 'content')
        for kwargs in ({'funding': 'CREDIT'}, {'funding': 'PAYMENT', 'payment': payment}):
            response = self.promote(**kwargs)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'promotion_already_open'), kwargs)
            self.assertEqual(response.json()['promotion_id'], str(promotion.pk))
        self.assertEqual(PromotionCreditUse.objects.count(), 0)


class BlockedActorTests(CreditBase):
    """Compte ou organisation bloqués : aucun crédit consommé, que le blocage précède la requête ou qu'il survienne
    entre les premiers contrôles et l'écriture (revérification sous le verrou)."""

    def setUp(self):
        super().setUp()
        self.pay_and_activate()

    def sanction(self):
        Sanction.objects.create(user=self.owner, sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='test')

    def deactivate(self):
        User.objects.filter(pk=self.owner.pk).update(is_active=False)

    def organization(self, **values):
        return lambda: Organization.objects.filter(pk=self.org.pk).update(**values)

    def assert_nothing_consumed(self):
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))

    def check(self, block, code, **promote):
        real = plans_services.holder_lock

        def lock_after_block(*args):
            block()
            return real(*args)

        sid = transaction.savepoint()
        with mock.patch.object(plans_services, 'holder_lock', side_effect=lock_after_block) as locked:
            response = self.promote(**promote)
        self.assertEqual(locked.call_count, 1)  # les premiers contrôles sont passés : c'est la seconde barrière
        self.assertIn(response.status_code, (403, 404), response.content)
        self.assert_nothing_consumed()
        transaction.savepoint_rollback(sid)

        block()
        response = self.promote(**promote)
        self.assertEqual((response.status_code, response.json()['code']), (403, code), response.content)
        self.assert_nothing_consumed()

    def test_sanctioned_account(self):
        self.check(self.sanction, 'DENY_SECURITY')

    def test_deactivated_account(self):
        self.check(self.deactivate, 'DENY_SECURITY')

    def test_suspended_organization(self):
        self.check(self.organization(active_restriction_measures='FULL_SUSPENSION'), 'DENY_SECURITY')

    def test_archived_organization(self):
        self.check(self.organization(lifecycle_status='ARCHIVED'), 'DENY_OBJECT_STATE')

    def test_publication_block_on_an_offer(self):
        self.check(self.organization(active_restriction_measures='PUBLICATION_BLOCK'), 'DENY_RESTRICTION')

    def test_profile_edit_block_on_the_organization_itself(self):
        self.check(self.organization(active_restriction_measures='PROFILE_EDIT_BLOCK'), 'DENY_RESTRICTION',
                   target_type='ORGANIZATION', target_id=str(self.org.pk))


class SummaryTests(CreditBase):
    def test_without_a_plan(self):
        credits = self.credits()
        self.assertEqual(
            {k: credits[k] for k in ('limit', 'used', 'remaining', 'over_limit', 'ui_state', 'resets_at', 'enforced')},
            {'limit': 0, 'used': 0, 'remaining': 0, 'over_limit': False, 'ui_state': 'LIMIT_REACHED',
             'resets_at': None, 'enforced': True})

    def test_used_remaining_and_reset_date_follow_the_consumption(self):
        self.pay_and_activate()
        body = self.client_for(self.owner).get(SUMMARY, **self.org_headers()).json()
        credits = self.credits()
        self.assertEqual(
            (credits['limit'], credits['used'], credits['remaining'], credits['ui_state'], credits['over_limit']),
            (2, 0, 2, 'INCLUDED', False))
        self.assertEqual(credits['resets_at'], body['current_entitlements'][0]['expires_at'])
        self.assertEqual(credits['source']['product_code'], 'PLAN_PRO_DEMO')
        self.promoted(self.offers[0])
        self.assertEqual((self.credits()['used'], self.credits()['remaining']), (1, 1))
        self.promoted(self.offers[1])
        credits = self.credits()
        self.assertEqual((credits['used'], credits['remaining'], credits['ui_state'], credits['upgrade_available']),
                         (2, 0, 'LIMIT_REACHED', True))

    def test_limited_view_has_the_figures_but_no_billing_data(self):
        self.pay_and_activate()
        self.promoted()
        editor = self.member('EDITOR')
        credits = self.credits(user=editor)
        self.assertEqual((credits['limit'], credits['used'], credits['remaining']), (2, 1, 1))
        self.assertIsNone(credits['resets_at'])
        self.assertNotIn('source', credits)

    def test_every_counted_capability_exposes_remaining(self):
        self.pay_and_activate()
        body = self.client_for(self.owner).get(SUMMARY, **self.org_headers()).json()
        counted = [c for c in body['capabilities'] if c['limit_type'] == 'COUNT']
        self.assertEqual(len(counted), 3)
        for item in counted:
            self.assertEqual(item['remaining'], max(item['limit'] - item['used'], 0), item['code'])


class ConsumerTests(CreditBase):
    """Une promotion sans paiement ne casse ni les statistiques, ni la modération, ni les échéances."""

    def test_stats_staff_list_and_expiry(self):
        self.pay_and_activate()
        promotion = self.promoted()
        started = promotions_services.list_started_promotions(ORG, self.org.pk)
        self.assertEqual([p.id for p in started], [promotion.pk])
        self.assertEqual(promotions_services.get_promotion_for_stats(promotion.pk).status, 'ACTIVE')
        for path in (f'/api/v1/stats/promotions/{promotion.pk}/', f'/api/v1/stats/promotions/{promotion.pk}/export/'):
            stats = self.client_for(self.owner).get(path, **self.org_headers())
            self.assertEqual(stats.status_code, 200, (path, stats.content[:300]))
        staff = self.moderator()
        listed = self.client_for(staff).get(f'{PROMOTIONS}staff/').json()['results'][0]
        self.assertEqual((listed['funding'], listed['payment']), ('CREDIT', None))
        mine = self.client_for(self.owner).get(PROMOTIONS, **self.org_headers()).json()['results'][0]
        self.assertEqual(mine['funding'], 'CREDIT')
        self.assertEqual(promotions_services.expire_promotions(now=promotion.ends_at), 1)
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.EXPIRED)


# --- Concurrence réelle (SQLite fichier) --------------------------------------------------------------------------

@unittest.skipUnless(connection.vendor == 'sqlite', "copie fichier d'une base de test SQLite")
@override_settings(CACHES=LOCMEM)
class CreditConcurrencyTests(FileDatabaseTestCase):
    """Droit créé sans achat : aucune ligne `HolderLock` au départ (première opération concurrente du titulaire)."""

    WORKERS = 5

    def setUp(self):
        cache.clear()
        self.assertTrue(connections['default'].settings_dict['NAME'].endswith('quota.sqlite3'))  # bien le fichier
        # La base peut avoir été vidée par un `TransactionTestCase` précédent : tout est créé ici.
        PromotionsSettings.get_solo()
        EntitlementsSettings.get_solo()
        self.capability, _ = Capability.objects.get_or_create(
            code=CAP, defaults={'label': 'Crédits de promotion', 'limit_type': 'COUNT'})
        self.package = PromotionPackage.objects.create(
            code='BOOST_COURSE', name='Boost', duration_days=7, credit_cost=1)
        city = City.objects.create(name='Ville de course')
        commune = Commune.objects.create(city=city, name='Commune de course')
        category = Category.objects.create(name='Course', slug='course-credit')
        self.seller = User.objects.create_user(email='course@example.com', password='x', full_name='Vendeur')
        self.offers = [
            Offer.objects.create(
                category_id=category.id, commune_id=commune.id, title=f'Offre de course {n}',
                description='Description suffisamment longue pour passer la validation du CDC.', price=100,
                main_image=make_test_image(), **owner_kwargs(self.seller))
            for n in range(self.WORKERS)
        ]
        self.right = self.add_right('PLAN_COURSE', days=29)
        self.ctx = identity_services.authorize_on(self.seller, 'USER', self.seller.pk, 'offer.edit')

    def add_right(self, code, *, days):
        """Droit d'un crédit, accordé sans achat."""
        product = Product.objects.create(code=code, sort_order=90)
        version = ProductVersion.objects.create(
            product=product, version=1, status='PUBLISHED', name=code, period_days=30, eligible_holder_types=['USER'])
        ProductVersionCapability.objects.create(version=version, capability=self.capability, limit_int=1)
        now = timezone.now()
        return Entitlement.objects.create(
            holder_type='USER', holder_id=self.seller.pk, product_version=version, source='GRANT',
            status=Entitlement.ACTIVE, starts_at=now - timedelta(days=1), expires_at=now + timedelta(days=days))

    def race(self, offer_of, key_of):
        results, barrier = [], threading.Barrier(self.WORKERS)
        real_allowance, real_save = plans_services.credit_allowance, HolderLock.save

        def slow_allowance(*args, **kwargs):
            value = real_allowance(*args, **kwargs)
            time.sleep(0.05)  # élargit la fenêtre entre le calcul des crédits et l'écriture
            return value

        def slow_save(lock, *args, **kwargs):
            time.sleep(0.1)  # tous les fils ont lu « absente » avant la première insertion
            return real_save(lock, *args, **kwargs)

        def work(number):
            try:
                barrier.wait(timeout=10)
                _promotion, created = promotions_services.create_promotion(
                    user=self.seller, ctx=self.ctx, target_type='OFFER', target_id=self.offers[offer_of(number)].pk,
                    package_code=self.package.code, currency='USD', city_id=None, category_id=None, method=None,
                    msisdn='', idempotency_key=key_of(number), funding='CREDIT')
                results.append('created' if created else 'replayed')
            except quotas.EntitlementDenied:
                results.append('denied')
            except Exception as exc:  # noqa: BLE001 - remonté par l'assertion
                results.append(repr(exc))
            finally:
                connections.close_all()

        with mock.patch.object(plans_services, 'credit_allowance', slow_allowance), \
                mock.patch.object(HolderLock, 'save', slow_save):
            threads = [threading.Thread(target=work, args=(n,)) for n in range(self.WORKERS)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=120)
        self.assertFalse(any(thread.is_alive() for thread in threads), "fils bloqués")
        return sorted(results)

    def assert_single_credit_taken(self):
        self.assertEqual(Promotion.objects.count(), 1)
        self.assertEqual(PromotionCreditUse.objects.get().entitlement_id, self.right.pk)
        self.assertEqual(HolderLock.objects.filter(holder_type='USER', holder_id=self.seller.pk).count(), 1)
        self.assertEqual(Payment.objects.count(), 0)

    def test_simultaneous_uses_of_the_last_credit_let_exactly_one_through(self):
        self.assertFalse(HolderLock.objects.exists())
        results = self.race(offer_of=lambda n: n, key_of=lambda n: f'race-key-{n:08d}')
        self.assertEqual(results, ['created'] + ['denied'] * (self.WORKERS - 1))
        self.assert_single_credit_taken()
        entry = AuditLog.objects.get(action='ENTITLEMENT_LIMIT_REACHED')
        self.assertEqual(entry.details, f'capability={CAP}; limit=1; used=1; operation=create_promotion')

    def test_simultaneous_uses_of_a_balance_spread_over_two_rights_let_exactly_one_through(self):
        second = self.add_right('PLAN_COURSE_2', days=40)
        PromotionPackage.objects.filter(pk=self.package.pk).update(credit_cost=2)
        results = self.race(offer_of=lambda n: n, key_of=lambda n: f'spread-key-{n:08d}')
        self.assertEqual(results, ['created'] + ['denied'] * (self.WORKERS - 1))
        promotion = Promotion.objects.get()
        self.assertEqual(
            sorted(PromotionCreditUse.objects.values_list('promotion_id', 'entitlement_id', 'amount')),
            sorted([(promotion.pk, self.right.pk, 1), (promotion.pk, second.pk, 1)]))

    def test_the_same_request_sent_at_once_takes_one_credit(self):
        results = self.race(offer_of=lambda n: 0, key_of=lambda n: 'race-same-key')
        self.assertEqual(results, ['created'] + ['replayed'] * (self.WORKERS - 1))
        self.assert_single_credit_taken()

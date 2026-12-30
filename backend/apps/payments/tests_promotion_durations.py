"""Promotions de 24 heures et de 3 jours (ECA-08-S1) : catalogue, paiement, expiration, crédits de plan, retour
arrière du semis. Règles 5, 7, 8, 9 et 11."""
import importlib
import io
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.apps import apps
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from apps.common.exception_handler import CodedAPIException
from apps.identity.models import User
from apps.moderation.models import AuditLog
from apps.platform_core.testing import dispatch_outbox_now

from . import promotions_services as ps
from .models import (
    FakeProviderEntry, Payment, Promotion, PromotionCreditUse, PromotionPackage, PromotionPackagePrice,
    ReconciliationCase, Refund,
)
from .providers.fake import deliver_entry
from .tests_promotion_credits import CreditBase
from .tests_promotions import PROMOTIONS, PromotionBase

SHORT = (('BOOST_24H_DEMO', 1, '1.00', '2800.00'), ('BOOST_3_DEMO', 3, '2.00', '5500.00'))
SEED = importlib.import_module('apps.payments.migrations.0008_seed_short_packages')


class ShortPackageCatalogTests(PromotionBase):
    def packages(self):
        return self.client.get(f'{PROMOTIONS}packages/').json()['results']

    def test_the_demo_formulas_are_listed_by_duration_with_their_prices(self):
        listed = self.packages()
        self.assertEqual([p['duration_days'] for p in listed], [1, 3, 7, 30])
        by_code = {p['code']: p for p in listed}
        for code, days, usd, cdf in SHORT:
            package = by_code[code]
            self.assertEqual((package['duration_days'], package['is_demo'], package['credit_cost']), (days, True, 1))
            self.assertEqual(package['prices'], [{'currency': 'CDF', 'amount': cdf}, {'currency': 'USD', 'amount': usd}])

    def test_price_and_availability_are_set_in_the_back_office(self):
        PromotionPackagePrice.objects.filter(package__code='BOOST_24H_DEMO', currency='USD').update(
            amount=Decimal('1.40'))
        self.assertEqual(self.buy(package='BOOST_24H_DEMO').json()['price_paid'], '1.40')
        PromotionPackage.objects.filter(code='BOOST_3_DEMO').update(is_active=False)
        self.assertNotIn('BOOST_3_DEMO', [p['code'] for p in self.packages()])
        other = self.make_offer(owner=self.owner, title='Une autre offre')
        self.assertEqual(self.buy(target_id=other.pk, package='BOOST_3_DEMO').json()['code'], 'package_not_purchasable')

    @override_settings(DJANGO_ENV='production')
    def test_demo_prices_are_never_sold_in_production(self):
        self.assertEqual(self.packages(), [])
        for code, *_ in SHORT:
            self.assertEqual(self.buy(package=code).json()['code'], 'package_not_purchasable')
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (0, 0))


class ShortDurationPaymentTests(PromotionBase):
    def test_each_duration_starts_only_on_confirmation_and_lasts_exactly_the_period(self):
        for index, (code, days, usd, _) in enumerate(SHORT):
            offer = self.make_offer(owner=self.owner, title=f'Offre courte {index}')
            response = self.buy(target_id=offer.pk, package=code)
            self.assertEqual(response.status_code, 201, response.content)
            promotion = Promotion.objects.get(pk=response.json()['id'])
            self.assertEqual((promotion.status, promotion.starts_at, promotion.price_paid),
                             (Promotion.PENDING_PAYMENT, None, Decimal(usd)))
            self.deliver_all()
            promotion.refresh_from_db()
            self.assertEqual(promotion.status, Promotion.ACTIVE)
            self.assertEqual(promotion.ends_at - promotion.starts_at, timedelta(days=days))
        self.assertEqual(Payment.objects.count(), 2)

    def test_a_failed_payment_gives_no_day_at_all(self):
        self.buy(package='BOOST_24H_DEMO', last4='0002')
        self.deliver_all()
        promotion = Promotion.objects.get()
        self.assertEqual((promotion.status, promotion.starts_at, promotion.ends_at), (Promotion.CANCELLED, None, None))

    def test_a_duplicate_webhook_does_not_extend_the_24_hours(self):
        promotion = self.active_promotion(package='BOOST_24H_DEMO')
        period = (promotion.starts_at, promotion.ends_at)
        deliver_entry(FakeProviderEntry.objects.get())
        dispatch_outbox_now()
        promotion.refresh_from_db()
        self.assertEqual((promotion.starts_at, promotion.ends_at), period)

    def test_24_hours_are_served_to_the_last_second_then_expire(self):
        promotion = self.active_promotion(package='BOOST_24H_DEMO')
        self.assertEqual(promotion.ends_at - promotion.starts_at, timedelta(hours=24))
        last = promotion.ends_at - timedelta(seconds=1)
        self.assertEqual(len(ps.sponsored_slots(now=last)), 1)
        self.assertEqual(ps.expire_promotions(now=last), 0)
        self.assertEqual(ps.sponsored_slots(now=promotion.ends_at), [])
        self.assertEqual(ps.expire_promotions(now=promotion.ends_at), 1)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.EXPIRED, 'period_elapsed'))
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'SUCCESSFUL')  # l'échéance ne réécrit pas le paiement (règle 8)

    def test_an_elapsed_period_does_not_block_a_new_purchase_before_the_cron(self):
        first = self.active_promotion(package='BOOST_24H_DEMO')
        self.assertEqual(self.buy(package='BOOST_24H_DEMO').json()['code'], 'promotion_already_open')
        now = first.ends_at
        Promotion.objects.filter(pk=first.pk).update(
            starts_at=first.starts_at - timedelta(days=1), ends_at=now - timedelta(days=1))
        again = self.buy(package='BOOST_24H_DEMO')
        self.assertEqual(again.status_code, 201, again.content)
        self.deliver_all()
        self.assertEqual([s['promotion_id'] for s in ps.sponsored_slots()], [again.json()['id']])
        call_command('expire_promotions', stdout=io.StringIO())
        first.refresh_from_db()
        self.assertEqual(first.status, Promotion.EXPIRED)


class LateConfirmationOnTakenTargetTests(PromotionBase):
    """Échec, rachat de la même cible, puis deux signaux de succès tardifs pour le premier paiement."""

    def staff(self):
        return User.objects.create_superuser(email='mod@example.com', password='x', full_name='Modération')

    def failed_then_bought_again(self):
        response = self.buy(package='BOOST_24H_DEMO', last4='0004')
        payment = Payment.objects.get()
        self.webhook(self.event_body(payment, kind='payment.failed'))
        dispatch_outbox_now()
        first = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual(first.status, Promotion.CANCELLED)
        again = self.buy(package='BOOST_24H_DEMO')
        self.deliver_all()
        return first, Promotion.objects.get(pk=again.json()['id']), payment

    def late_success(self, payment):
        for number in (1, 2):
            payment.refresh_from_db()
            self.webhook(self.event_body(payment, event_id=f'evt_late_{number}'))
            dispatch_outbox_now()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'SUCCESSFUL')

    def assert_not_activated(self, first, payment):
        first.refresh_from_db()
        self.assertEqual((first.status, first.status_reason, first.starts_at, first.payment_id),
                         (Promotion.CANCELLED, 'target_already_promoted', None, payment.pk))
        refund = Refund.objects.get()
        self.assertEqual((refund.payment_id, refund.status, refund.reason_code),
                         (payment.pk, 'REQUESTED', 'service_not_rendered'))
        flagged = AuditLog.objects.get(action='PAYMENT_UNSERVED_FLAGGED')
        self.assertEqual(flagged.details, 'detail=target_already_promoted')
        case = ReconciliationCase.objects.get(dedup_key=f'UNSERVED:{payment.pk}')
        self.assertEqual(case.detail_code, 'target_already_promoted')

    def test_another_active_promotion_keeps_the_late_one_out(self):
        first, second, payment = self.failed_then_bought_again()
        self.late_success(payment)
        self.assert_not_activated(first, payment)
        self.assertEqual([s['promotion_id'] for s in ps.sponsored_slots()], [str(second.pk)])

    def test_a_staff_suspension_is_not_bypassed_and_a_replay_stays_without_effect(self):
        first, second, payment = self.failed_then_bought_again()
        ps.suspend_promotion(second.pk, self.staff(), 'non_compliant')
        self.late_success(payment)
        self.assert_not_activated(first, payment)
        self.assertEqual(ps.sponsored_slots(), [])
        # La cible se libère ensuite : un rejeu de la confirmation n'active toujours pas le paiement à rembourser.
        Promotion.objects.filter(pk=second.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        ps.on_payment_succeeded({'purpose_type': 'promotion', 'purpose_id': str(first.pk),
                                 'payment_id': str(payment.pk), 'total_amount': str(payment.total_amount)})
        self.assert_not_activated(first, payment)
        self.assertEqual(ps.sponsored_slots(), [])


class PeriodBoundaryTests(PromotionBase):
    def staff(self):
        return User.objects.create_superuser(email='mod@example.com', password='x', full_name='Modération')

    def ensure_free(self, promotion, now):
        with mock.patch.object(timezone, 'now', return_value=now):
            ps._ensure_no_open_promotion(promotion.target_type, promotion.target_id, None, None, None)

    def test_the_target_is_free_exactly_at_the_end_and_not_before(self):
        promotion = self.active_promotion(package='BOOST_24H_DEMO')
        with self.assertRaises(CodedAPIException):
            self.ensure_free(promotion, promotion.ends_at - timedelta(microseconds=1))
        self.ensure_free(promotion, promotion.ends_at)

    def test_an_elapsed_promotion_can_no_longer_be_suspended(self):
        promotion = self.active_promotion(package='BOOST_24H_DEMO')
        staff = self.staff()
        with mock.patch.object(timezone, 'now', return_value=promotion.ends_at):
            with self.assertRaises(CodedAPIException) as refused:
                ps.suspend_promotion(promotion.pk, staff, 'non_compliant')
        self.assertEqual(refused.exception.status_code, 409)
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        self.assertFalse(AuditLog.objects.filter(action='PROMOTION_SUSPENDED').exists())

    def test_a_suspended_and_elapsed_promotion_no_longer_blocks(self):
        promotion = self.active_promotion(package='BOOST_24H_DEMO')
        ps.suspend_promotion(promotion.pk, self.staff(), 'non_compliant')
        self.assertEqual(self.buy(package='BOOST_24H_DEMO').json()['code'], 'promotion_already_open')
        Promotion.objects.filter(pk=promotion.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        response = self.buy(package='BOOST_24H_DEMO')
        self.assertEqual(response.status_code, 201, response.content)


class ShortDurationCreditTests(CreditBase):
    def test_a_credit_pays_24_hours_or_3_days_without_any_payment(self):
        self.pay_and_activate()
        payments = Payment.objects.count()
        for offer, (code, days, _, _) in zip(self.offers, SHORT):
            promotion = self.promoted(offer, package=code)
            self.assertEqual((promotion.status, promotion.funding, promotion.price_paid),
                             (Promotion.ACTIVE, 'CREDIT', Decimal('0.00')))
            self.assertEqual(promotion.ends_at - promotion.starts_at, timedelta(days=days))
        self.assertEqual(list(PromotionCreditUse.objects.values_list('amount', flat=True)), [1, 1])
        self.assertEqual(Payment.objects.count(), payments)
        self.assert_denied(self.promote(self.offers[2], package='BOOST_24H_DEMO'), limit=2, used=2)

    def test_a_demo_formula_is_not_creditable_in_production(self):
        self.pay_and_activate()
        with override_settings(DJANGO_ENV='production'):
            for code, *_ in SHORT:
                response = self.promote(package=code)
                self.assertEqual((response.status_code, response.json()['code']), (409, 'package_not_purchasable'))
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))

    def test_the_credit_cost_of_a_short_formula_is_set_in_the_back_office(self):
        self.pay_and_activate()
        PromotionPackage.objects.filter(code='BOOST_24H_DEMO').update(credit_cost=2)
        self.promoted(package='BOOST_24H_DEMO')
        self.assertEqual(self.credits()['used'], 2)

    def test_expiry_returns_no_credit_and_the_target_can_be_promoted_again(self):
        self.pay_and_activate()
        first = self.promoted(package='BOOST_24H_DEMO')
        Promotion.objects.filter(pk=first.pk).update(
            starts_at=first.starts_at - timedelta(days=2), ends_at=first.ends_at - timedelta(days=2))
        self.promoted(package='BOOST_24H_DEMO')  # avant le cron
        self.assertEqual(ps.expire_promotions(), 1)
        self.assertEqual(self.credits()['used'], 2)
        self.assertFalse(PromotionCreditUse.objects.filter(released_at__isnull=False).exists())


class SeedReversalTests(PromotionBase):
    def test_reversal_deletes_unused_formulas_and_deactivates_the_used_ones(self):
        self.active_promotion(package='BOOST_24H_DEMO')
        SEED.unseed(apps, None)
        used = PromotionPackage.objects.get(code='BOOST_24H_DEMO')
        self.assertFalse(used.is_active)
        self.assertEqual(used.prices.count(), 2)
        self.assertFalse(PromotionPackage.objects.filter(code='BOOST_3_DEMO').exists())
        self.assertFalse(PromotionPackagePrice.objects.filter(package__code='BOOST_3_DEMO').exists())
        self.assertEqual(
            list(PromotionPackage.objects.filter(code__in=('BOOST_7_DEMO', 'BOOST_30_DEMO'))
                 .order_by('sort_order').values_list('code', 'sort_order')),
            [('BOOST_7_DEMO', 0), ('BOOST_30_DEMO', 1)])

    def test_seeding_again_never_overwrites_back_office_settings(self):
        PromotionPackagePrice.objects.filter(package__code='BOOST_3_DEMO', currency='USD').update(
            amount=Decimal('9.00'))
        PromotionPackage.objects.filter(code='BOOST_7_DEMO').update(sort_order=50)
        SEED.seed(apps, None)
        self.assertEqual(PromotionPackagePrice.objects.get(package__code='BOOST_3_DEMO', currency='USD').amount,
                         Decimal('9.00'))
        self.assertEqual(PromotionPackage.objects.get(code='BOOST_7_DEMO').sort_order, 50)

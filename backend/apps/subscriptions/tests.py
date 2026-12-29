"""DEMO-H : abonnements aux services (webhook signé, idempotence, renouvellement sans prélèvement, échéances)."""
import io
import json
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common.testing_clock import OrderedClockMixin
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.payments import services as payment_services
from apps.payments.models import FakeProviderEntry, Payment, ProviderEvent, ReconciliationCase, Refund
from apps.payments.providers.base import ProviderTimeout
from apps.payments.providers.fake import FakeProvider, build_event_body, deliver_entry
from apps.payments.tests_support import PaymentsBase, ctx_header, fake_provider, msisdn
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import Subscription, SubscriptionCharge, SubscriptionPlan, SubscriptionsSettings


@fake_provider
class SubscriptionsBase(PaymentsBase):
    def setUp(self):
        super().setUp()
        payment_services.set_purpose_enabled('subscription', True)
        self.editor = self.member('EDITOR')
        self.analyst = self.member('ANALYST')
        self.fan = self.user('fan.abo@example.com', 'Chantal Abonnée')
        self.fan2 = self.user('fan2.abo@example.com', 'David Abonné')
        self.anon = APIClient()

    def user(self, email, name):
        from apps.identity.models import User
        return User.objects.create_user(email=email, password='x', full_name=name)

    def header(self):
        return ctx_header('ORGANIZATION', self.org.pk)

    def plan_data(self, **overrides):
        return {'name': 'Maintenance mensuelle', 'description': 'Une visite par mois.', 'price': '30.00',
                'currency': 'USD', 'period': 'MONTHLY', **overrides}

    def create_plan(self, user=None, **overrides):
        response = self.client_for(user or self.owner).post(
            reverse('subscriptions-manage-plans'), self.plan_data(**overrides), format='json', **self.header())
        self.assertEqual(response.status_code, 201, response.content)
        return SubscriptionPlan.objects.get(pk=response.json()['id'])

    def subscribe(self, plan, user=None, last4='0001', key=None):
        return self.client_for(user or self.fan).post(
            reverse('subscriptions-subscribe', args=[plan.pk]), {'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}},
            format='json', HTTP_IDEMPOTENCY_KEY=key or self.key())

    def renew(self, subscription, user=None, last4='0001', key=None):
        return self.client_for(user or self.fan).post(
            reverse('subscriptions-renew', args=[subscription.pk]), {'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}},
            format='json', HTTP_IDEMPOTENCY_KEY=key or self.key())

    def active_subscription(self, plan, user=None):
        response = self.subscribe(plan, user=user)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        subscription = Subscription.objects.get(pk=response.json()['id'])
        self.assertEqual(subscription.status, Subscription.ACTIVE)
        return subscription

    def set_end(self, subscription, delta):
        Subscription.objects.filter(pk=subscription.pk).update(current_period_end=timezone.now() + delta)
        subscription.refresh_from_db()
        return subscription


class PlanManagementTests(SubscriptionsBase):
    def test_owner_and_editor_create_plans_analyst_cannot(self):
        plan = self.create_plan()
        self.assertEqual((plan.price, plan.currency, plan.period), (Decimal('30.00'), 'USD', 'MONTHLY'))
        self.create_plan(user=self.editor, name='Pack annuel', period='ANNUAL', price='300.00')
        analyst = self.client_for(self.analyst)
        self.assertEqual(analyst.post(reverse('subscriptions-manage-plans'), self.plan_data(), format='json', **self.header()).status_code, 403)
        self.assertEqual(analyst.get(reverse('subscriptions-manage-plans'), **self.header()).status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action='SUBSCRIPTION_PLAN_CREATED', actor=self.owner).exists())

    def test_personal_context_and_strangers(self):
        personal = self.client_for(self.owner).post(reverse('subscriptions-manage-plans'), self.plan_data(), format='json')
        self.assertEqual(personal.json()['code'], 'organizer_context_required')
        plan = self.create_plan()
        stranger = self.client_for(self.fan)
        for name in ('subscriptions-manage-plan-detail', 'subscriptions-manage-subscribers'):
            self.assertEqual(stranger.get(reverse(name, args=[plan.pk])).status_code, 404, name)
        self.assertEqual(stranger.patch(reverse('subscriptions-manage-plan-detail', args=[plan.pk]), {'name': 'x y z'}, format='json').status_code, 404)

    def test_provider_can_offer_plans(self):
        from apps.identity.models import ProviderProfile
        profile = ProviderProfile.objects.create(user=self.fan, display_name='Fan Services', bio='Atelier')
        header = ctx_header('PROVIDER', profile.pk)
        response = self.client_for(self.fan).post(
            reverse('subscriptions-manage-plans'), self.plan_data(currency='CDF', price='45000.00', period='QUARTERLY'),
            format='json', **header)
        self.assertEqual(response.status_code, 201, response.content)
        listing = self.anon.get(reverse('subscriptions-plans'), {'owner_type': 'PROVIDER', 'owner_id': str(profile.pk)}).json()
        self.assertEqual((listing['count'], listing['results'][0]['owner']['display_name']), (1, 'Fan Services'))

    def test_invalid_input(self):
        client = self.client_for(self.owner)
        for overrides, field in (({'price': '0'}, 'price'), ({'price': '-3'}, 'price'), ({'period': 'WEEKLY'}, 'period'),
                                 ({'currency': 'EUR'}, 'currency'), ({'name': 'ab'}, 'name')):
            response = client.post(reverse('subscriptions-manage-plans'), self.plan_data(**overrides), format='json', **self.header())
            self.assertIn(field, response.json(), overrides)

    def test_public_listing_needs_an_owner_and_hides_inactive_plans(self):
        plan = self.create_plan()
        self.assertEqual(self.anon.get(reverse('subscriptions-plans')).json()['count'], 0)
        query = {'owner_type': 'ORGANIZATION', 'owner_id': str(self.org.pk)}
        self.assertEqual(self.anon.get(reverse('subscriptions-plans'), query).json()['count'], 1)
        self.assertEqual(self.anon.get(reverse('subscriptions-plan-detail', args=[plan.pk])).status_code, 200)
        self.client_for(self.owner).patch(
            reverse('subscriptions-manage-plan-detail', args=[plan.pk]), {'is_active': False}, format='json')
        self.assertEqual(self.anon.get(reverse('subscriptions-plans'), query).json()['count'], 0)
        self.assertEqual(self.anon.get(reverse('subscriptions-plan-detail', args=[plan.pk])).status_code, 404)
        self.assertEqual(self.subscribe(plan).json()['code'], 'plan_inactive')

    def test_price_is_locked_after_the_first_subscription(self):
        plan = self.create_plan()
        client = self.client_for(self.owner)
        url = reverse('subscriptions-manage-plan-detail', args=[plan.pk])
        self.assertEqual(client.patch(url, {'price': '35.00'}, format='json').json()['price'], '35.00')
        self.active_subscription(plan)
        for body in ({'price': '40.00'}, {'currency': 'CDF'}, {'period': 'ANNUAL'}):
            response = client.patch(url, body, format='json')
            self.assertEqual((response.status_code, response.json()['code']), (409, 'plan_locked'), body)
        self.assertEqual(client.patch(url, {'name': 'Nouveau nom'}, format='json').json()['name'], 'Nouveau nom')
        managed = client.get(url).json()
        self.assertEqual((managed['locked'], managed['subscribers_count'], managed['active_subscribers']), (True, 1, 1))

    def test_plan_limit(self):
        SubscriptionsSettings.objects.update_or_create(pk=SubscriptionsSettings.SINGLETON_ID, defaults={'max_plans_per_owner': 1})
        self.create_plan()
        response = self.client_for(self.owner).post(
            reverse('subscriptions-manage-plans'), self.plan_data(name='Autre'), format='json', **self.header())
        self.assertEqual((response.status_code, response.json()['code']), (409, 'plan_limit_reached'))

    def test_suspended_owner_has_no_public_plans_and_cannot_be_subscribed_to(self):
        from apps.identity.testing import make_suspended
        plan = self.create_plan()
        make_suspended(self.org)
        self.assertEqual(self.anon.get(reverse('subscriptions-plan-detail', args=[plan.pk])).status_code, 404)
        self.assertEqual(self.subscribe(plan).json()['code'], 'plan_inactive')


class SubscribeFlowTests(SubscriptionsBase):
    def setUp(self):
        super().setUp()
        self.plan = self.create_plan()

    def test_no_activation_before_the_signed_webhook(self):
        response = self.subscribe(self.plan)
        body = response.json()
        self.assertEqual((response.status_code, body['status'], body['has_access'], body['current_period_end']),
                         (201, 'PENDING_PAYMENT', False, None))
        payment = Payment.objects.get()
        # Prix de la base, aucune commission ni frais plateforme ; bénéficiaire = le propriétaire de la formule.
        self.assertEqual((payment.total_amount, payment.provider_fee, payment.purpose_type), (Decimal('30.00'), 0, 'subscription'))
        self.assertEqual((payment.beneficiary_type, payment.beneficiary_id), ('ORGANIZATION', self.org.pk))
        dispatch_outbox_now()
        self.assertEqual(Subscription.objects.get().status, 'PENDING_PAYMENT')
        self.deliver_all()
        mine = self.client_for(self.fan).get(reverse('subscriptions-mine-detail', args=[body['id']])).json()
        self.assertEqual((mine['status'], mine['has_access'], len(mine['charges'])), ('ACTIVE', True, 1))
        charge = mine['charges'][0]
        self.assertEqual((charge['status'], charge['payment']['status'], charge['payment']['receipt']['item_amount']),
                         ('PAID', 'SUCCESSFUL', '30.00'))
        subscription = Subscription.objects.get()
        self.assertEqual(subscription.current_period_end, services.add_months(subscription.current_period_start, 1))
        self.assertTrue(AuditLog.objects.filter(action='SUBSCRIPTION_PERIOD_PAID').exists())

    def test_client_cannot_set_the_price_or_declare_success(self):
        client = self.client_for(self.fan)
        url = reverse('subscriptions-subscribe', args=[self.plan.pk])
        pay = {'method': 'MPESA', 'msisdn': msisdn('0001')}
        response = client.post(url, {'amount': '0.01', 'payment': pay}, format='json', HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(response.json()['code'], 'amount_not_accepted')
        self.assertEqual(client.post(url, {'payment': pay}, format='json').json()['code'], 'idempotency_key_required')
        self.assertEqual(self.anon.post(url, {}).status_code, 401)
        self.assertEqual(Subscription.objects.count(), 0)
        subscription = Subscription.objects.create(plan=self.plan, subscriber_id=self.fan.pk, price=Decimal('30.00'),
                                                   currency='USD', period='MONTHLY')
        for method in ('post', 'patch', 'put'):
            self.assertEqual(getattr(client, method)(
                reverse('subscriptions-mine-detail', args=[subscription.pk]), {'status': 'ACTIVE'}, format='json').status_code, 405)

    def test_invalid_signature_activates_nothing(self):
        self.subscribe(self.plan)
        payment = Payment.objects.get()
        for kwargs in ({'secret': 'mauvais'}, {'signed': False}):
            self.assertEqual(self.webhook(self.event_body(payment), **kwargs).status_code, 401)
        dispatch_outbox_now()
        self.assertEqual(Subscription.objects.get().status, Subscription.PENDING_PAYMENT)

    def test_duplicate_webhook_and_replayed_event_apply_once(self):
        self.subscribe(self.plan, last4='0005')
        self.deliver_all()
        entry = FakeProviderEntry.objects.get()
        self.assertEqual(self.webhook(build_event_body(entry)).json()['status'], 'duplicate')
        from apps.platform_core.models import OutboxEvent
        end = Subscription.objects.get().current_period_end
        services.on_payment_succeeded(OutboxEvent.objects.get(event_type='payments.payment_succeeded').payload)
        dispatch_outbox_now()
        self.assertEqual(Subscription.objects.get().current_period_end, end)  # la période n'est pas allongée deux fois
        self.assertEqual((SubscriptionCharge.objects.filter(status='PAID').count(), ProviderEvent.objects.count()), (1, 1))
        self.assertEqual(AuditLog.objects.filter(action='SUBSCRIPTION_PERIOD_PAID').count(), 1)

    def test_failure_cancels_and_allows_a_new_attempt(self):
        self.subscribe(self.plan, last4='0002')
        self.deliver_all()
        subscription = Subscription.objects.get()
        self.assertEqual((subscription.status, subscription.status_reason), ('CANCELLED', 'payment_closed'))
        self.assertEqual(SubscriptionCharge.objects.get().status, 'CANCELLED')
        self.assertEqual(self.subscribe(self.plan).status_code, 201)

    def test_expiry_cancels_the_never_paid_subscription(self):
        self.subscribe(self.plan, last4='0003')
        Payment.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        payment_services.expire_due_payments()
        dispatch_outbox_now()
        self.assertEqual((Payment.objects.get().status, Subscription.objects.get().status), ('EXPIRED', 'CANCELLED'))

    def test_amount_mismatch_activates_nothing(self):
        self.subscribe(self.plan, last4='0007')
        self.deliver_all()
        self.assertEqual((Payment.objects.get().status, Subscription.objects.get().status),
                         ('RECONCILIATION_REQUIRED', 'PENDING_PAYMENT'))
        self.assertTrue(ReconciliationCase.objects.filter(case_type='AMOUNT_MISMATCH').exists())

    def test_discordant_amount_in_the_event_is_refused(self):
        self.subscribe(self.plan)
        payment = Payment.objects.get()
        SubscriptionCharge.objects.update(amount=Decimal('31.00'))
        payload = {'purpose_type': 'subscription', 'purpose_id': str(payment.purpose_id), 'payment_id': str(payment.id),
                   'total_amount': str(payment.total_amount)}
        services.on_payment_succeeded(payload)  # ne lève pas : le cas de rapprochement doit survivre à la transaction
        self.assertEqual(Subscription.objects.get().status, Subscription.PENDING_PAYMENT)
        from apps.payments.models import ReconciliationCase
        self.assertTrue(ReconciliationCase.objects.filter(dedup_key=f'UNSERVED:{payment.id}').exists())

    def test_missing_webhook_is_caught_up_by_reconciliation(self):
        self.subscribe(self.plan, last4='0006')
        self.deliver_all()
        self.assertEqual(Subscription.objects.get().status, Subscription.PENDING_PAYMENT)
        payment_services.reconcile()
        dispatch_outbox_now()
        self.assertEqual(Subscription.objects.get().status, Subscription.ACTIVE)
        self.assertTrue(ReconciliationCase.objects.filter(case_type='MISSING_WEBHOOK').exists())

    def test_network_cut_then_retry_never_charges_twice(self):
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout('coupure')):
            first = self.subscribe(self.plan, key='cle-coupure-0001')
        self.assertEqual((first.status_code, first.json()['charges'][0]['payment']['status']), (201, 'INITIATED'))
        second = self.subscribe(self.plan, key='cle-coupure-0001')
        third = self.subscribe(self.plan, key='cle-coupure-0001')
        self.assertEqual((second.status_code, third.status_code), (200, 200))
        self.assertEqual(second['Idempotent-Replayed'], 'true')
        self.assertEqual((Subscription.objects.count(), Payment.objects.count(), FakeProviderEntry.objects.count()), (1, 1, 1))
        self.deliver_all()
        self.assertEqual(Subscription.objects.get().status, Subscription.ACTIVE)
        other = self.create_plan(name='Autre formule')
        self.assertEqual(self.subscribe(other, key='cle-coupure-0001').json()['code'], 'idempotency_conflict')

    def test_a_second_live_subscription_to_the_same_plan_is_refused(self):
        self.assertEqual(self.subscribe(self.plan, last4='0004').status_code, 201)  # reste en attente
        response = self.subscribe(self.plan)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'already_subscribed'))
        self.assertEqual(self.subscribe(self.plan, user=self.fan2).status_code, 201)  # un autre compte le peut
        self.assertEqual(Subscription.objects.count(), 2)

    def test_switches(self):
        with mock.patch.object(FakeProvider, 'supports_merchant_payout', False):
            response = self.subscribe(self.plan)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'payments_disabled'))
        payment_services.set_purpose_enabled('subscription', False)
        self.assertEqual(self.subscribe(self.plan).json()['code'], 'payments_disabled')
        payment_services.set_purpose_enabled('subscription', True)
        SubscriptionsSettings.objects.update_or_create(
            pk=SubscriptionsSettings.SINGLETON_ID, defaults={'subscriptions_enabled': False})
        self.assertEqual(self.subscribe(self.plan).json()['code'], 'subscriptions_disabled')
        self.assertEqual((Subscription.objects.count(), Payment.objects.count()), (0, 0))

    def test_my_subscriptions_are_private_and_owner_sees_names_only(self):
        mine = self.active_subscription(self.plan)
        self.active_subscription(self.plan, user=self.fan2)
        client = self.client_for(self.fan)
        page = client.get(reverse('subscriptions-mine')).json()
        self.assertEqual((page['count'], page['results'][0]['id']), (1, str(mine.pk)))
        other = Subscription.objects.exclude(pk=mine.pk).get()
        self.assertEqual(client.get(reverse('subscriptions-mine-detail', args=[other.pk])).status_code, 404)
        self.assertEqual(client.get(reverse('subscriptions-mine'), {'status': 'bidon'}).status_code, 400)
        rows = self.client_for(self.owner).get(reverse('subscriptions-manage-subscribers', args=[self.plan.pk])).json()['results']
        self.assertEqual(sorted(row['subscriber']['display_name'] for row in rows), ['Chantal A.', 'David A.'])
        text = json.dumps(rows)
        for secret in ('fan.abo', 'fan2.abo', str(self.fan.pk), str(self.fan2.pk)):
            self.assertNotIn(secret, text)

    def test_a_never_paid_subscription_is_not_listed_as_a_subscriber(self):
        self.subscribe(self.plan, last4='0004')
        self.assertEqual(self.client_for(self.owner).get(
            reverse('subscriptions-manage-subscribers', args=[self.plan.pk])).json()['count'], 0)


class RenewalTests(SubscriptionsBase):
    def setUp(self):
        super().setUp()
        self.plan = self.create_plan()
        self.sub = self.active_subscription(self.plan)

    def test_renewal_is_closed_until_the_window_opens(self):
        response = self.renew(self.sub)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'renewal_not_open'))
        self.assertIn('renewal_open_from', response.json())
        body = self.client_for(self.fan).get(reverse('subscriptions-mine-detail', args=[self.sub.pk])).json()
        self.assertEqual((body['can_renew'], body['can_cancel']), (False, True))

    def test_renewal_inside_the_window_is_a_new_payment_that_extends_from_the_old_end(self):
        self.set_end(self.sub, timedelta(days=3))
        old_end = self.sub.current_period_end
        response = self.renew(self.sub)
        body = response.json()
        self.assertEqual((response.status_code, body['status'], body['charges'][0]['status'], body['charges'][0]['sequence']),
                         (201, 'ACTIVE', 'PENDING_PAYMENT', 2))
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(self.renew(self.sub, key=self.key()).json()['code'], 'renewal_pending')
        self.deliver_all()
        self.sub.refresh_from_db()
        self.assertEqual((self.sub.status, self.sub.current_period_end), ('ACTIVE', services.add_months(old_end, 1)))
        self.assertEqual(SubscriptionCharge.objects.filter(status='PAID').count(), 2)

    def test_replayed_renewal_never_creates_a_second_payment(self):
        self.set_end(self.sub, timedelta(days=3))
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout('coupure')):
            first = self.renew(self.sub, key='cle-renouv-0001')
        self.assertEqual(first.status_code, 201)
        second = self.renew(self.sub, key='cle-renouv-0001')
        self.assertEqual((second.status_code, second['Idempotent-Replayed']), (200, 'true'))
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(FakeProviderEntry.objects.count(), 2)
        self.deliver_all()
        self.assertEqual(SubscriptionCharge.objects.filter(status='PAID').count(), 2)
        self.assertEqual(self.subscribe(self.plan, user=self.fan, key='cle-renouv-0001').json()['code'], 'idempotency_conflict')

    def test_failed_renewal_keeps_the_subscription_and_allows_a_retry(self):
        self.set_end(self.sub, timedelta(days=3))
        self.renew(self.sub, last4='0002')
        self.deliver_all()
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.ACTIVE)
        self.assertEqual(SubscriptionCharge.objects.filter(status='CANCELLED').count(), 1)
        self.assertEqual(self.renew(self.sub).status_code, 201)

    def test_late_renewal_after_the_end_restarts_from_now(self):
        self.set_end(self.sub, -timedelta(days=2))
        services.run_due()
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.PAST_DUE)
        self.assertTrue(self.client_for(self.fan).get(
            reverse('subscriptions-mine-detail', args=[self.sub.pk])).json()['can_renew'])
        self.assertEqual(self.renew(self.sub).status_code, 201)
        self.deliver_all()
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.ACTIVE)
        self.assertGreater(self.sub.current_period_end, timezone.now() + timedelta(days=27))

    def test_expired_and_cancelled_subscriptions_cannot_be_renewed(self):
        for status in (Subscription.EXPIRED, Subscription.CANCELLED, Subscription.PENDING_PAYMENT):
            Subscription.objects.filter(pk=self.sub.pk).update(status=status)
            response = self.renew(self.sub)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'subscription_not_renewable'), status)

    def test_a_renewal_of_a_deactivated_plan_is_refused(self):
        self.set_end(self.sub, timedelta(days=3))
        self.client_for(self.owner).patch(
            reverse('subscriptions-manage-plan-detail', args=[self.plan.pk]), {'is_active': False}, format='json')
        self.assertEqual(self.renew(self.sub).json()['code'], 'plan_inactive')
        self.assertEqual(Subscription.objects.get().status, Subscription.ACTIVE)  # l'abonnement en cours n'est pas coupé

    def test_nobody_else_can_renew(self):
        self.set_end(self.sub, timedelta(days=3))
        self.assertEqual(self.renew(self.sub, user=self.fan2).status_code, 404)


class CancelTests(SubscriptionsBase):
    def setUp(self):
        super().setUp()
        self.plan = self.create_plan()
        self.sub = self.active_subscription(self.plan)

    def test_cancel_keeps_the_paid_period_and_stops_reminders_and_renewal(self):
        response = self.client_for(self.fan).post(reverse('subscriptions-cancel', args=[self.sub.pk]))
        body = response.json()
        self.assertEqual((response.status_code, body['status'], body['status_reason'], body['has_access']),
                         (200, 'CANCELLED', 'cancelled_by_subscriber', True))
        self.assertTrue(AuditLog.objects.filter(action='SUBSCRIPTION_CANCELLED', actor=self.fan).exists())
        again = self.client_for(self.fan).post(reverse('subscriptions-cancel', args=[self.sub.pk]))
        self.assertEqual(again.json()['code'], 'subscription_not_cancellable')
        self.set_end(self.sub, timedelta(days=1))
        self.assertEqual(services.run_due()['reminders'], 0)
        self.assertEqual(self.renew(self.sub).json()['code'], 'subscription_not_renewable')
        self.set_end(self.sub, -timedelta(days=1))
        counts = services.run_due()
        self.assertEqual((counts['past_due'], Subscription.objects.get().status), (0, Subscription.CANCELLED))
        self.assertFalse(services.has_access(Subscription.objects.get()))

    def test_only_the_subscriber_can_cancel(self):
        self.assertEqual(self.client_for(self.fan2).post(reverse('subscriptions-cancel', args=[self.sub.pk])).status_code, 404)
        self.assertEqual(self.client_for(self.owner).post(reverse('subscriptions-cancel', args=[self.sub.pk])).status_code, 404)
        self.assertEqual(self.anon.post(reverse('subscriptions-cancel', args=[self.sub.pk])).status_code, 401)

    def test_a_late_payment_never_reactivates_a_cancelled_subscription(self):
        self.set_end(self.sub, timedelta(days=3))
        self.renew(self.sub, last4='0004')  # confirmation différée
        self.client_for(self.fan).post(reverse('subscriptions-cancel', args=[self.sub.pk]))
        old_end = Subscription.objects.get().current_period_end
        self.deliver_all()
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, Subscription.CANCELLED)
        self.assertEqual(self.sub.current_period_end, services.add_months(old_end, 1))  # la période payée est acquise


class DueDatesTests(OrderedClockMixin, SubscriptionsBase):
    def setUp(self):
        super().setUp()
        self.plan = self.create_plan()
        self.sub = self.active_subscription(self.plan)

    def reminders(self):
        return Notification.objects.filter(user_id=self.fan.pk, title__icontains='échéance')

    def test_no_automatic_debit_ever(self):
        self.set_end(self.sub, -timedelta(days=30))
        before = (Payment.objects.count(), SubscriptionCharge.objects.count())
        for _ in range(3):
            services.run_due()
        dispatch_outbox_now()
        self.assertEqual((Payment.objects.count(), SubscriptionCharge.objects.count()), before)

    def test_reminders_at_seven_days_and_one_day_each_sent_once(self):
        self.set_end(self.sub, timedelta(days=20))
        self.assertEqual(services.run_due()['reminders'], 0)
        self.set_end(self.sub, timedelta(days=6, hours=12))
        self.assertEqual(services.run_due()['reminders'], 1)
        self.assertEqual(services.run_due()['reminders'], 0)  # rejeu : rien de plus
        dispatch_outbox_now()
        notes = list(self.reminders())
        self.assertEqual(len(notes), 1)
        self.assertIn('Maintenance mensuelle', notes[0].content)
        self.assertIn('Rien n\'est prélevé automatiquement', notes[0].content)
        self.assertEqual(notes[0].link, f'/subscriptions/{self.sub.pk}')
        self.set_end(self.sub, timedelta(hours=20))
        self.assertEqual(services.run_due()['reminders'], 1)
        self.assertEqual(services.run_due()['reminders'], 0)
        dispatch_outbox_now()
        self.assertEqual(self.reminders().count(), 2)
        self.assertIn('demain', self.reminders().latest('created_at').content)

    def test_a_renewal_resets_the_reminders(self):
        self.set_end(self.sub, timedelta(days=3))
        services.run_due()
        self.renew(self.sub)
        self.deliver_all()
        subscription = Subscription.objects.get()
        self.assertIsNone(subscription.reminded_first_at)
        self.assertEqual(self.reminders().count(), 1)
        self.assertEqual(services.run_due()['reminders'], 0)  # nouvelle échéance lointaine

    def test_no_reminder_while_a_renewal_payment_is_pending(self):
        self.set_end(self.sub, timedelta(days=3))
        self.renew(self.sub, last4='0004')
        self.assertEqual(services.run_due()['reminders'], 0)

    def test_past_due_then_expired_after_the_grace_period(self):
        self.set_end(self.sub, -timedelta(hours=1))
        counts = services.run_due()
        self.assertEqual((counts['past_due'], counts['expired']), (1, 0))
        self.assertEqual(Subscription.objects.get().status, Subscription.PAST_DUE)
        self.assertEqual(services.run_due()['past_due'], 0)  # rejeu
        self.set_end(self.sub, -timedelta(days=8))
        self.assertEqual(services.run_due()['expired'], 1)
        subscription = Subscription.objects.get()
        self.assertEqual((subscription.status, subscription.status_reason), (Subscription.EXPIRED, 'grace_elapsed'))
        self.assertTrue(AuditLog.objects.filter(action='SUBSCRIPTION_PAST_DUE').exists())
        self.assertTrue(AuditLog.objects.filter(action='SUBSCRIPTION_EXPIRED').exists())
        self.assertFalse(services.has_access(subscription))

    def test_far_overdue_goes_through_past_due_to_expired_in_one_run(self):
        self.set_end(self.sub, -timedelta(days=40))
        counts = services.run_due()
        self.assertEqual((counts['past_due'], counts['expired']), (1, 1))

    def test_cron_cancels_periods_left_without_payment(self):
        charge = SubscriptionCharge.objects.get(sequence=1)
        sub2 = Subscription.objects.create(plan=self.plan, subscriber_id=self.fan2.pk, price=Decimal('30.00'),
                                           currency='USD', period='MONTHLY')
        orphan = SubscriptionCharge.objects.create(subscription=sub2, subscriber_id=self.fan2.pk, sequence=1,
                                                   amount=Decimal('30.00'), currency='USD', idempotency_key='cle-orpheline-1')
        SubscriptionCharge.objects.filter(pk=orphan.pk).update(created_at=timezone.now() - timedelta(hours=2))
        out = io.StringIO()
        call_command('renew_subscriptions', stdout=out)
        self.assertIn('annulées : 1', out.getvalue())
        orphan.refresh_from_db()
        sub2.refresh_from_db()
        self.assertEqual((orphan.status, sub2.status, sub2.status_reason), ('CANCELLED', 'CANCELLED', 'no_payment'))
        self.assertEqual(SubscriptionCharge.objects.get(pk=charge.pk).status, 'PAID')
        self.assertEqual(services.run_due()['cancelled_charges'], 0)

    def test_a_period_with_a_payment_is_never_cancelled_by_the_cron(self):
        self.set_end(self.sub, timedelta(days=3))
        self.renew(self.sub, last4='0004')
        SubscriptionCharge.objects.filter(sequence=2).update(created_at=timezone.now() - timedelta(hours=2), payment_id=None)
        services.run_due()
        charge = SubscriptionCharge.objects.get(sequence=2)
        self.assertEqual((charge.status, charge.payment_id), ('PENDING_PAYMENT', Payment.objects.get(purpose_id=charge.id).pk))

    def test_reminder_is_dropped_if_the_subscription_changed_meanwhile(self):
        self.set_end(self.sub, timedelta(hours=20))
        services.run_due()
        self.client_for(self.fan).post(reverse('subscriptions-cancel', args=[self.sub.pk]))
        dispatch_outbox_now()
        self.assertEqual(self.reminders().count(), 0)


class RefundAndCalendarTests(SubscriptionsBase):
    def test_full_refund_of_the_only_period_ends_access_but_the_payment_stays_successful(self):
        plan = self.create_plan()
        sub = self.active_subscription(plan)
        payment = Payment.objects.get()
        refund = payment_services.request_refund(
            payment.pk, '30.00', 'goodwill', source='SYSTEM', requested_by_id=self.fan.pk, idempotency_key='abo-refund-0001')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        dispatch_outbox_now()
        sub.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((payment.status, Refund.objects.get().status), ('SUCCESSFUL', 'REFUNDED'))
        self.assertEqual((sub.status, sub.status_reason, SubscriptionCharge.objects.get().status),
                         ('CANCELLED', 'refunded', 'REFUNDED'))
        self.assertFalse(services.has_access(sub))

    def test_partial_refund_changes_nothing(self):
        plan = self.create_plan()
        sub = self.active_subscription(plan)
        payment = Payment.objects.get()
        refund = payment_services.request_refund(
            payment.pk, '5.00', 'goodwill', source='SYSTEM', requested_by_id=self.fan.pk, idempotency_key='abo-refund-0002')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        dispatch_outbox_now()
        sub.refresh_from_db()
        self.assertEqual((sub.status, SubscriptionCharge.objects.get().status), ('ACTIVE', 'PAID'))

    def test_add_months_clamps_to_the_end_of_the_month(self):
        start = datetime(2027, 1, 31, 10, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(services.add_months(start, 1), datetime(2027, 2, 28, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(services.add_months(start, 3), datetime(2027, 4, 30, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(services.add_months(start, 12), datetime(2028, 1, 31, 10, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(services.add_months(datetime(2028, 1, 31, tzinfo=dt_timezone.utc), 1).day, 29)  # bissextile

    def test_quarterly_and_annual_periods(self):
        quarterly = self.create_plan(name='Trimestrielle', period='QUARTERLY')
        annual = self.create_plan(name='Annuelle', period='ANNUAL', price='250.00')
        for plan, months in ((quarterly, 3), (annual, 12)):
            sub = self.active_subscription(plan)
            self.assertEqual(sub.current_period_end, services.add_months(sub.current_period_start, months))

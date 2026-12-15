"""R-BACK-1 : correctifs issus de la relecture du backend (paiements) et de l'audit « argent et billets »."""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import caches
from django.test import override_settings
from django.utils import timezone

from apps.identity.models import User
from apps.moderation.models import AuditLog
from apps.platform_core.testing import dispatch_outbox_now

from . import api_helpers, finance_services, plans_services, services, states
from .models import Entitlement, FakeProviderEntry, Payment, ReconciliationCase, Refund
from .providers.fake import deliver_entry
from .tests_payments import STAFF_SETTINGS
from .tests_plans import PURCHASES, PlanBase
from .tests_support import PaymentsBase, fake_provider, msisdn

SHARED_LOCMEM = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'rback1-default'},
    'shared': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'rback1-shared'},
}


class CancelPurchaseTests(PlanBase):
    def test_cancel_stays_200_when_the_payment_closed_subscriber_ran_first(self):
        """Avec la diffusion immédiate de l'outbox, `on_payment_closed` clôt l'achat DANS `cancel_payment` : l'annulation
        réussie ne doit pas répondre 409."""
        with mock.patch.object(services, '_submit_to_provider'):
            response = self.buy()
        url = f"{PURCHASES}{response.json()['id']}/cancel/"
        real = services.cancel_payment

        def cancel_then_dispatch(*args, **kwargs):
            result = real(*args, **kwargs)
            dispatch_outbox_now()  # équivalent de `on_commit` + OUTBOX_INLINE_DISPATCH=True
            return result

        with mock.patch.object(services, 'cancel_payment', side_effect=cancel_then_dispatch):
            cancelled = self.client_for(self.owner).post(url, **self.org_headers())
        self.assertEqual((cancelled.status_code, cancelled.json()['status']), (200, 'CLOSED'), cancelled.content)
        self.assertIn(cancelled.json()['close_reason'], ('cancelled', 'payment_closed'))
        self.assertEqual(Entitlement.objects.get().status, Entitlement.REVOKED)


class AmountComparisonTests(PlanBase):
    def test_plan_is_activated_when_the_provider_fee_is_passed_through(self):
        with mock.patch.object(services, '_submit_to_provider'):
            response = self.buy()
        payment = Payment.objects.get()
        Payment.objects.filter(pk=payment.pk).update(
            provider_fee=Decimal('0.40'), total_amount=payment.item_amount + Decimal('0.40'))
        payment.refresh_from_db()
        plans_services.on_payment_succeeded({
            'purpose_type': 'plan', 'purpose_id': str(payment.purpose_id), 'payment_id': str(payment.id),
            'total_amount': str(payment.total_amount), 'transition_id': str(uuid.uuid4())})
        self.assertEqual(Entitlement.objects.get().status, Entitlement.ACTIVE, response.content)
        self.assertEqual(ReconciliationCase.objects.count(), 0)


class UnservedPaymentTests(PlanBase):
    def test_successful_payment_without_service_opens_a_case_and_a_refund_request(self):
        with mock.patch.object(services, '_submit_to_provider'):
            self.buy()
        payment = Payment.objects.get()
        Payment.objects.filter(pk=payment.pk).update(status=states.SUCCESSFUL)
        from .models import Purchase
        Purchase.objects.update(price_paid=Decimal('99.00'))  # discordance
        payload = {'purpose_type': 'plan', 'purpose_id': str(payment.purpose_id), 'payment_id': str(payment.id),
                   'total_amount': str(payment.total_amount), 'transition_id': str(uuid.uuid4())}
        plans_services.on_payment_succeeded(payload)  # ne lève pas : les écritures survivent à la transaction
        plans_services.on_payment_succeeded(payload)  # rejeu : toujours un seul cas, une seule demande
        self.assertEqual(Entitlement.objects.get().status, Entitlement.PENDING)
        self.assertEqual(ReconciliationCase.objects.filter(dedup_key=f'UNSERVED:{payment.id}').count(), 1)
        refund = Refund.objects.get()
        self.assertEqual((refund.status, refund.amount, refund.reason_code), (states.R_REQUESTED, payment.total_amount,
                                                                              'service_not_rendered'))
        self.assertTrue(AuditLog.objects.filter(action='PAYMENT_UNSERVED_FLAGGED').exists())


@fake_provider
class RefundWebhookTests(PaymentsBase):
    def setUp(self):
        super().setUp()
        self.staff1 = User.objects.create_superuser(email='fin1@example.com', password='x', full_name='Finance Un')
        self.paid = self.make_payment('0001', amount='10.00')
        deliver_entry(FakeProviderEntry.objects.get(kind='PAYMENT'))
        self.paid.refresh_from_db()

    def refund_body(self, refund, event_id):
        return {'event_id': event_id, 'type': 'refund.succeeded', 'merchant_reference': refund.public_reference,
                'provider_reference': 'prov-refund', 'amount': str(refund.amount), 'currency': refund.currency}

    @override_settings(**STAFF_SETTINGS)
    def test_signed_success_before_the_submission_was_recorded_is_applied(self):
        refund = services.request_refund(self.paid.pk, '10.00', 'error', source='STAFF', requested_by_id=self.staff1.pk,
                                         idempotency_key=self.key(), actor=self.staff1)
        Refund.objects.filter(pk=refund.pk).update(status=states.R_APPROVED)  # approuvé, transmission pas encore notée
        self.assertEqual(self.webhook(self.refund_body(refund, 'evt_early')).json()['status'], 'applied')
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_REFUNDED)

    @override_settings(**STAFF_SETTINGS)
    def test_signed_success_on_a_requested_refund_opens_a_case(self):
        refund = services.request_refund(self.paid.pk, '10.00', 'error', source='STAFF', requested_by_id=self.staff1.pk,
                                         idempotency_key=self.key(), actor=self.staff1)
        self.assertEqual(self.webhook(self.refund_body(refund, 'evt_unexpected')).json()['status'], 'flagged')
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_REQUESTED)  # aucune décision du personnel n'est contournée
        self.assertEqual(ReconciliationCase.objects.filter(refund=refund, case_type='INCOHERENT_EVENT').count(), 1)

    @override_settings(**STAFF_SETTINGS)
    def test_unknown_payment_and_unknown_refund_are_404_not_500(self):
        with self.assertRaises(services.CodedAPIException) as caught:
            services.request_refund(uuid.uuid4(), '1.00', 'error', source='STAFF', requested_by_id=self.staff1.pk,
                                    idempotency_key=self.key(), actor=self.staff1)
        self.assertEqual((caught.exception.status_code, caught.exception.get_codes()), (404, 'not_found'))
        with self.assertRaises(services.CodedAPIException) as caught:
            services.approve_refund(uuid.uuid4(), self.staff1)
        self.assertEqual(caught.exception.status_code, 404)
        response = self.client_for(self.staff1).post(
            '/api/v1/payments/staff/refunds/',
            {'payment_id': str(uuid.uuid4()), 'amount': '1.00', 'reason_code': 'error'}, format='json',
            HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(response.status_code, 404, response.content)

    @override_settings(**STAFF_SETTINGS)
    def test_staff_reason_code_is_a_closed_list(self):
        client = self.client_for(self.staff1)
        body = {'payment_id': str(self.paid.pk), 'amount': '1.00', 'reason_code': '=HYPERLINK("http://x")'}
        refused = client.post('/api/v1/payments/staff/refunds/', body, format='json', HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertEqual(Refund.objects.count(), 0)
        body['reason_code'] = 'duplicate'
        created = client.post('/api/v1/payments/staff/refunds/', body, format='json', HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(created.status_code, 201, created.content)


class CsvInjectionTests(PaymentsBase):
    def test_text_cells_starting_with_a_formula_prefix_are_neutralised(self):
        for dangerous in ('=1+1', '+SUM(A1)', '-2', '@cmd', '\tx', '\rx'):
            self.assertEqual(finance_services.csv_safe(dangerous), "'" + dangerous)
        self.assertEqual(finance_services.csv_safe('normal'), 'normal')
        self.assertEqual(finance_services.csv_safe(Decimal('-5.00')), Decimal('-5.00'))  # un nombre n'est pas du texte

    @fake_provider
    def test_export_rows_are_sanitised(self):
        payment = self.make_payment('0001')
        deliver_entry(FakeProviderEntry.objects.get(kind='PAYMENT'))
        services.open_refund_request(payment.pk, reason_code='=cmd|calc', idempotency_key='csv-test-0001')
        now = timezone.now()
        _, rows = finance_services._rows('refunds', now - timedelta(days=1), now + timedelta(days=1))
        self.assertIn("'=cmd|calc", [cell for row in rows for cell in row])


@fake_provider
class WebhookRejectionTests(PaymentsBase):
    BODY = {'event_id': 'evt_x', 'type': 'payment.succeeded', 'merchant_reference': 'nope', 'amount': '1.00',
            'currency': 'USD'}

    def test_ipv6_is_grouped_by_slash_64_and_mapped_addresses_by_ipv4(self):
        self.assertEqual(api_helpers.normalize_ip('2001:db8:1:2:aaaa:bbbb:cccc:dddd'), '2001:db8:1:2::/64')
        self.assertEqual(api_helpers.normalize_ip('2001:db8:1:2:1::9'), '2001:db8:1:2::/64')
        self.assertEqual(api_helpers.normalize_ip('::ffff:10.0.0.5'), '10.0.0.5')
        self.assertEqual(api_helpers.normalize_ip('10.0.0.5'), '10.0.0.5')
        self.assertEqual(api_helpers.normalize_ip('pas une ip'), 'invalid')

    @override_settings(CACHES=SHARED_LOCMEM)
    def test_only_failures_are_limited_and_rejections_are_aggregated_in_the_audit_log(self):
        caches['shared'].clear()
        statuses = [self.webhook(self.BODY, signed=False).status_code for _ in range(services.WEBHOOK_FAILURE_LIMIT + 3)]
        self.assertEqual(statuses[0], 401)
        self.assertEqual(statuses[-1], 429)
        # Un flot de rejets n'écrit pas une ligne par requête : première + une ligne tous les N.
        self.assertEqual(AuditLog.objects.filter(action='WEBHOOK_REJECTED').count(), 1)
        # Un appel correctement signé n'est jamais limité, même depuis une adresse qui a échoué.
        good = self.webhook(self.BODY)
        self.assertEqual((good.status_code, good.json()['status']), (200, 'unknown_reference'))


@fake_provider
class FingerprintTests(PaymentsBase):
    def test_same_key_with_another_number_ending_with_the_same_digits_is_a_conflict(self):
        purpose = uuid.uuid4()
        common = dict(idempotency_key='fp-key-00000001', payer_user_id=self.owner.pk, payer_context_type='USER',
                      payer_context_id=self.owner.pk, purpose_type='plan', purpose_id=purpose, item_amount='10.00',
                      currency='USD', method='MPESA')
        first = services.create_payment(msisdn='+243810000001', **common)
        replay = services.create_payment(msisdn='+243810000001', **common)
        self.assertEqual((first.payment_id, replay.created), (replay.payment_id, False))
        with self.assertRaises(services.IdempotencyConflict):
            services.create_payment(msisdn='+243820000001', **common)  # mêmes 4 derniers chiffres, autre numéro
        self.assertEqual(Payment.objects.count(), 1)
        self.assertNotIn('810000001', Payment.objects.get().request_fingerprint)

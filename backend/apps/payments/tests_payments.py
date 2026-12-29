"""Moteur de paiement générique (L1-12) : succès, échec, expiration, webhook dupliqué ou à signature invalide, coupure
réseau puis nouvelle tentative, remboursement, rapprochement avec écart, immuabilité, absence de route de succès."""
import time
from decimal import Decimal
from unittest import mock

from django.apps import apps as django_apps
from django.core.checks import Error
from django.test import override_settings
from django.utils import timezone

from apps.common.testing_clock import OrderedClockMixin
from apps.identity.models import User
from apps.moderation.models import AuditLog
from apps.platform_core.models import OutboxEvent

from . import checks, services, states
from .models import (
    FakeProviderEntry, LedgerEntry, Payment, ProviderEvent, ReconciliationCase, Refund,
)
from .providers import get_active_provider
from .providers.base import ChargeRequest, ProviderTimeout
from .providers.fake import FakeProvider, deliver_entry
from .tests_support import SECRET, PaymentsBase, fake_provider, msisdn


def events_of(kind):
    return OutboxEvent.objects.filter(event_type=kind)


@fake_provider
class SuccessFailureExpiryTests(PaymentsBase):
    def test_success_only_on_signed_webhook(self):
        payment = self.make_payment('0001')
        self.assertEqual(payment.status, states.PENDING)  # la création ne déclare jamais un succès
        self.assertEqual(events_of('payments.payment_succeeded').count(), 0)
        responses = deliver_entry(FakeProviderEntry.objects.get())
        self.assertEqual(responses[0].json(), {'status': 'applied'})
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)
        self.assertIsNotNone(payment.confirmed_at)
        self.assertEqual(events_of('payments.payment_succeeded').count(), 1)
        payload = events_of('payments.payment_succeeded').get().payload
        self.assertEqual(payload['total_amount'], '10.00')
        self.assertNotIn('msisdn', str(payload))

    def test_failure(self):
        payment = self.make_payment('0002')
        deliver_entry(FakeProviderEntry.objects.get())
        payment.refresh_from_db()
        self.assertEqual((payment.status, payment.status_reason), (states.FAILED, 'provider_failed'))
        self.assertEqual(events_of('payments.payment_closed').get().payload['final_status'], 'FAILED')
        self.assertEqual(events_of('payments.payment_succeeded').count(), 0)

    def test_expiry_requires_a_provider_answer(self):
        payment = self.make_payment('0003')  # aucun webhook, relevé « échec »
        Payment.objects.filter(pk=payment.pk).update(expires_at=timezone.now() - timezone.timedelta(minutes=1))
        counts = services.expire_due_payments()
        payment.refresh_from_db()
        self.assertEqual((payment.status, payment.status_reason, counts['expired']), (states.EXPIRED, 'window_elapsed', 1))

    def test_unreachable_provider_never_expires_a_payment(self):
        payment = self.make_payment('0001')
        Payment.objects.filter(pk=payment.pk).update(expires_at=timezone.now() - timezone.timedelta(minutes=1))
        with mock.patch.object(FakeProvider, 'fetch_status', side_effect=ProviderTimeout('x')):
            services.expire_due_payments()
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.RECONCILIATION_REQUIRED)

    def test_expiry_job_confirms_a_success_the_webhook_missed(self):
        payment = self.make_payment('0006')  # relevé « succès », webhook jamais reçu
        Payment.objects.filter(pk=payment.pk).update(expires_at=timezone.now() - timezone.timedelta(minutes=1))
        services.expire_due_payments()
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)

    def test_deferred_success_waits_for_the_command(self):
        payment = self.make_payment('0004')
        self.assertEqual(payment.status, states.PENDING)
        deliver_entry(FakeProviderEntry.objects.get())
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)

    def test_webhook_before_the_creation_response(self):
        payment = self.make_payment('0009')
        self.assertEqual(payment.status, states.SUCCESSFUL)
        self.assertTrue(payment.provider_reference)
        self.assertEqual(events_of('payments.payment_succeeded').count(), 1)
        self.assertEqual(events_of('payments.payment_pending').count(), 0)  # PENDING n'a jamais existé


@fake_provider
class WebhookSecurityTests(PaymentsBase):
    def test_duplicate_webhook_has_one_effect(self):
        payment = self.make_payment('0005')  # le faux fournisseur envoie deux fois le même événement
        responses = deliver_entry(FakeProviderEntry.objects.get())
        self.assertEqual([r.json()['status'] for r in responses], ['applied', 'duplicate'])
        self.assertEqual(ProviderEvent.objects.count(), 1)
        self.assertEqual(events_of('payments.payment_succeeded').count(), 1)
        self.assertEqual(LedgerEntry.objects.filter(payment=payment, to_status=states.SUCCESSFUL).count(), 1)

    def test_replay_of_the_same_event_id_by_hand(self):
        payment = self.make_payment('0004')
        body = self.event_body(payment)
        self.assertEqual(self.webhook(body).json()['status'], 'applied')
        self.assertEqual(self.webhook(body).json()['status'], 'duplicate')
        self.assertEqual(events_of('payments.payment_succeeded').count(), 1)

    def test_invalid_signature_changes_nothing(self):
        payment = self.make_payment('0004')
        body = self.event_body(payment)
        for label, kwargs in (
            ('mauvais secret', {'secret': 'another-secret'}), ('absente', {'signed': False}),
            ('hors fenêtre', {'timestamp': int(time.time()) - 3600}),
        ):
            with self.subTest(label):
                response = self.webhook(body, **kwargs)
                self.assertEqual((response.status_code, response.json()['code']), (401, 'invalid_signature'))
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.PENDING)
        self.assertEqual(ProviderEvent.objects.count(), 0)  # un rejet n'est jamais stocké (D14)
        rejected = AuditLog.objects.filter(action='WEBHOOK_REJECTED')
        self.assertEqual(rejected.count(), 3)
        self.assertNotIn(SECRET, ' '.join(rejected.values_list('details', flat=True)))

    def test_tampered_body_is_rejected(self):
        payment = self.make_payment('0004')
        from .providers.fake import sign
        raw = b'{"event_id": "evt_1", "type": "payment.failed", "merchant_reference": "' + payment.public_reference.encode() + b'"}'
        header = sign(SECRET, raw)
        from rest_framework.test import APIClient
        response = APIClient().post(
            '/api/v1/payments/webhooks/fake/', data=raw.replace(b'failed', b'succeeded'),
            content_type='application/json', HTTP_X_CONNECTE_SIGNATURE=header,
        )
        self.assertEqual(response.status_code, 401)

    def test_unknown_provider_is_404_and_get_is_refused(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().post('/api/v1/payments/webhooks/laxpaie/', data=b'{}', content_type='application/json').status_code, 404)
        self.assertEqual(APIClient().get('/api/v1/payments/webhooks/fake/').status_code, 405)

    def test_signed_but_unreadable_body_stores_nothing(self):
        response = self.webhook(b'not json')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_payload'))
        self.assertEqual(ProviderEvent.objects.count(), 0)

    def test_unknown_reference_is_recorded_and_flagged_with_200(self):
        response = self.webhook({'event_id': 'evt_x', 'type': 'payment.succeeded', 'merchant_reference': 'PAY-ZZZZZZZZ',
                                 'provider_reference': 'FP-NONE', 'amount': '10.00', 'currency': 'USD'})
        self.assertEqual((response.status_code, response.json()['status']), (200, 'unknown_reference'))
        self.assertEqual(ProviderEvent.objects.get().outcome, 'UNKNOWN_REFERENCE')
        self.assertEqual(ReconciliationCase.objects.filter(case_type='UNKNOWN_PROVIDER_PAYMENT').count(), 1)

    def test_different_amount_is_flagged_never_confirmed(self):
        payment = self.make_payment('0007')  # le webhook annonce un autre montant
        deliver_entry(FakeProviderEntry.objects.get())
        payment.refresh_from_db()
        self.assertEqual((payment.status, payment.status_reason), (states.RECONCILIATION_REQUIRED, 'amount_mismatch'))
        self.assertEqual(events_of('payments.payment_succeeded').count(), 0)
        self.assertEqual(ReconciliationCase.objects.filter(case_type='AMOUNT_MISMATCH').count(), 1)

    def test_success_after_expiry_opens_a_case_and_is_not_a_success(self):
        payment = self.make_payment('0004')
        Payment.objects.filter(pk=payment.pk).update(status=states.EXPIRED)
        self.assertEqual(self.webhook(self.event_body(payment)).json()['status'], 'flagged')
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.RECONCILIATION_REQUIRED)
        self.assertEqual(events_of('payments.payment_succeeded').count(), 0)

    def test_failure_after_success_leaves_the_payment_and_opens_a_case(self):
        payment = self.make_payment('0004')
        self.webhook(self.event_body(payment))
        self.assertEqual(self.webhook(self.event_body(payment, 'payment.failed', event_id='evt_other')).json()['status'], 'flagged')
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)
        self.assertEqual(ReconciliationCase.objects.filter(case_type='INCOHERENT_EVENT').count(), 1)

    def test_webhook_amount_of_a_failed_event_is_not_compared(self):
        payment = self.make_payment('0004')
        self.assertEqual(self.webhook(self.event_body(payment, 'payment.failed', amount='1.00')).json()['status'], 'applied')

    def test_no_secret_no_webhook(self):
        payment = self.make_payment('0004')
        with override_settings(PAYMENTS_FAKE_WEBHOOK_SECRET=''):
            # Sans secret, le fournisseur n'est pas actif : aucune notification n'est acceptée.
            self.assertEqual(self.webhook(self.event_body(payment), secret='').status_code, 404)
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.PENDING)


@fake_provider
class IdempotencyAndNetworkTests(PaymentsBase):
    def test_same_key_five_times_is_one_payment(self):
        import uuid
        key, purpose = self.key(), uuid.uuid4()
        ids = {self.make_payment(key=key, purpose_id=purpose).pk for _ in range(5)}
        self.assertEqual(len(ids), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(FakeProviderEntry.objects.count(), 1)

    def test_same_key_different_request_is_a_conflict(self):
        import uuid
        key, purpose = self.key(), uuid.uuid4()
        first = self.make_payment(key=key, amount='10.00', purpose_id=purpose)
        with self.assertRaises(services.IdempotencyConflict):
            services.create_payment(
                idempotency_key=key, payer_user_id=self.owner.pk, payer_context_type='USER', payer_context_id=self.owner.pk,
                purpose_type='plan', purpose_id=purpose, item_amount='99.00', currency='USD', method='MPESA',
                msisdn=msisdn('0001'),
            )
        self.assertEqual(Payment.objects.get().pk, first.pk)

    def test_network_cut_then_retry_does_not_double_charge(self):
        import uuid
        key, purpose = self.key(), uuid.uuid4()
        original = FakeProvider.create_payment
        calls = {'n': 0}

        def flaky(provider, request):
            calls['n'] += 1
            if calls['n'] == 1:
                raise ProviderTimeout('coupure')
            return original(provider, request)

        with mock.patch.object(FakeProvider, 'create_payment', flaky):
            first = self.make_payment(key=key, purpose_id=purpose)
            self.assertEqual((first.status, first.status_reason), (states.INITIATED, 'provider_timeout'))
            second = self.make_payment(key=key, purpose_id=purpose)  # même clé : retransmission avec la même référence marchande
        self.assertEqual(second.pk, first.pk)
        self.assertEqual(second.status, states.PENDING)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(FakeProviderEntry.objects.count(), 1)  # un seul débit côté fournisseur

    def test_provider_deduplicates_by_merchant_reference(self):
        request = ChargeRequest('PAY-DEDUPE01', Decimal('5.00'), 'USD', 'MPESA', msisdn('0001'))
        provider = FakeProvider()
        self.assertEqual(provider.create_payment(request), provider.create_payment(request))
        self.assertEqual(FakeProviderEntry.objects.count(), 1)

    def test_timeout_scenario_leaves_the_state_unknown_not_failed(self):
        payment = self.make_payment('0008')
        self.assertEqual((payment.status, payment.status_reason), (states.INITIATED, 'provider_timeout'))

    def test_only_the_last_four_digits_are_kept(self):
        payment = self.make_payment('0001')
        self.assertEqual(payment.msisdn_last4, '0001')
        dump = ' '.join(str(v) for v in Payment.objects.values().get().values())
        dump += ' '.join(str(v) for v in LedgerEntry.objects.values_list('reason_code', flat=True))
        self.assertNotIn('2438100', dump)

    def test_amounts_are_decimal_and_currency_is_stored(self):
        payment = self.make_payment(amount='28000.00', currency='CDF')
        payment.refresh_from_db()
        self.assertIsInstance(payment.total_amount, Decimal)
        self.assertEqual((payment.total_amount, payment.currency, payment.provider_fee), (Decimal('28000.00'), 'CDF', Decimal('0.00')))

    def test_disabled_switch_and_global_switch_refuse(self):
        from .models import PaymentsSettings, PurposeSwitch
        PurposeSwitch.objects.filter(purpose_type='plan').update(enabled=False)
        with self.assertRaises(services.PaymentsDisabled):
            self.make_payment()
        PurposeSwitch.objects.filter(purpose_type='plan').update(enabled=True)
        PaymentsSettings.objects.filter(pk=PaymentsSettings.SINGLETON_ID).update(payments_enabled=False)
        with self.assertRaises(services.PaymentsDisabled):
            self.make_payment()
        self.assertEqual(Payment.objects.count(), 0)


class ProviderConfigurationTests(PaymentsBase):
    @override_settings(**{**dict(PAYMENTS_PROVIDER='fake', PAYMENTS_ALLOW_FAKE_PROVIDER=True), 'DJANGO_ENV': 'production'})
    def test_fake_provider_is_never_active_in_production(self):
        self.assertIsNone(get_active_provider())
        self.assertEqual([e.id for e in checks.check_fake_provider(None)], ['payments.E001'])

    @override_settings(PAYMENTS_PROVIDER='fake', PAYMENTS_ALLOW_FAKE_PROVIDER=False, DJANGO_ENV='dev')
    def test_fake_provider_needs_an_explicit_authorisation(self):
        self.assertIsNone(get_active_provider())
        self.assertTrue(all(isinstance(e, Error) for e in checks.check_fake_provider(None)))

    @override_settings(PAYMENTS_PROVIDER='', DJANGO_ENV='test')
    def test_no_provider_means_payments_unavailable_without_fallback(self):
        self.assertIsNone(get_active_provider())
        with self.assertRaises(services.PaymentsDisabled):
            self.make_payment()

    @override_settings(**{**dict(PAYMENTS_PROVIDER='fake', PAYMENTS_ALLOW_FAKE_PROVIDER=True), 'DJANGO_ENV': 'production'})
    def test_the_delivery_command_refuses_to_run_in_production(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('fake_provider_deliver', all=True)


STAFF_SETTINGS = dict(PAYMENTS_DEMO_STAFF_BYPASS=True)


@fake_provider
class RefundTests(OrderedClockMixin, PaymentsBase):
    def setUp(self):
        super().setUp()
        self.staff1 = User.objects.create_superuser(email='fin1@example.com', password='x', full_name='Finance Un')
        self.staff2 = User.objects.create_superuser(email='fin2@example.com', password='x', full_name='Finance Deux')
        self.paid = self.make_payment('0001', amount='10.00')
        deliver_entry(FakeProviderEntry.objects.get(kind='PAYMENT'))
        self.paid.refresh_from_db()
        self.assertEqual(self.paid.status, states.SUCCESSFUL)

    def request(self, amount='10.00', key=None, actor=None, source='STAFF'):
        actor = actor or self.staff1
        return services.request_refund(
            self.paid.pk, amount, 'customer_request', source=source, requested_by_id=actor.pk,
            idempotency_key=key or self.key(), actor=actor if source == 'STAFF' else None,
        )

    @override_settings(**STAFF_SETTINGS)
    def test_refund_is_a_distinct_object_and_leaves_the_payment_untouched(self):
        before = Payment.objects.filter(pk=self.paid.pk).values().get()
        refund = self.request()
        refund = services.approve_refund(refund.pk, self.staff2)
        self.assertEqual(refund.status, states.R_SUBMITTED)  # APPROUVÉ n'est pas REMBOURSÉ
        deliver_entry(FakeProviderEntry.objects.get(kind='REFUND'))
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_REFUNDED)
        after = Payment.objects.filter(pk=self.paid.pk).values().get()
        for row in (before, after):
            row.pop('updated_at'), row.pop('lock_seq')  # champs techniques (horodatage, verrou)
        self.assertEqual(before, after)  # règle 8 : aucun remboursement ne réécrit le paiement
        self.assertEqual(events_of('payments.refund_changed').count(), 2)  # SUBMITTED puis REFUNDED
        self.assertTrue(events_of('payments.refund_changed').order_by('-created_at').first().payload['is_full'])
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertTrue({'REFUND_REQUESTED', 'REFUND_APPROVED'} <= actions)

    @override_settings(**STAFF_SETTINGS)
    def test_four_eyes_the_requester_cannot_approve(self):
        refund = self.request()
        with self.assertRaises(services.CodedAPIException) as caught:
            services.approve_refund(refund.pk, self.staff1)
        self.assertEqual(caught.exception.get_codes() if hasattr(caught.exception, 'get_codes') else '', 'four_eyes_required')
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_REQUESTED)

    def test_staff_actions_are_refused_without_the_second_factor(self):
        with self.assertRaises(services.CodedAPIException) as caught:
            self.request()
        self.assertEqual(caught.exception.get_codes(), 'second_factor_required')
        self.assertEqual(Refund.objects.count(), 0)

    @override_settings(**STAFF_SETTINGS)
    def test_a_user_without_the_finance_permission_is_refused(self):
        with self.assertRaises(services.CodedAPIException) as caught:
            self.request(actor=self.owner)
        self.assertEqual(caught.exception.get_codes(), 'DENY_PERMISSION')

    @override_settings(**STAFF_SETTINGS)
    def test_cumulative_ceiling_and_idempotent_creation(self):
        first = self.request('6.00', key='refund-key-0001')
        self.assertEqual(self.request('6.00', key='refund-key-0001').pk, first.pk)  # rejeu : même objet
        with self.assertRaises(services.CodedAPIException) as caught:
            self.request('6.00')  # 12 > 10
        self.assertEqual(caught.exception.get_codes(), 'refund_exceeds_payment')
        self.assertEqual(Refund.objects.count(), 1)
        with self.assertRaises(services.IdempotencyConflict):
            self.request('7.00', key='refund-key-0001')
        self.request('4.00')  # 6 + 4 = 10 : pile le plafond

    @override_settings(**STAFF_SETTINGS)
    def test_only_a_successful_payment_is_refundable(self):
        other = self.make_payment('0004')
        with self.assertRaises(services.CodedAPIException) as caught:
            services.request_refund(other.pk, '1.00', 'x', source='STAFF', requested_by_id=self.staff1.pk,
                                    idempotency_key=self.key(), actor=self.staff1)
        self.assertEqual(caught.exception.get_codes(), 'payment_not_refundable')

    @override_settings(**STAFF_SETTINGS)
    def test_a_failed_refund_frees_the_ceiling(self):
        failing = self.make_payment('0011', amount='20.00')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=failing.public_reference))
        refund = services.request_refund(failing.pk, '20.00', 'x', source='STAFF', requested_by_id=self.staff1.pk,
                                         idempotency_key=self.key(), actor=self.staff1)
        refund = services.approve_refund(refund.pk, self.staff2)
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_FAILED)
        failing.refresh_from_db()
        self.assertEqual(failing.status, states.SUCCESSFUL)  # le paiement ne bouge pas
        services.request_refund(failing.pk, '20.00', 'retry', source='STAFF', requested_by_id=self.staff1.pk,
                                idempotency_key=self.key(), actor=self.staff1)

    def test_system_refund_is_submitted_without_staff_and_polling_confirms_it(self):
        refund = self.request(source='SYSTEM')
        self.assertEqual(refund.status, states.R_SUBMITTED)
        counts = services.poll_refunds()
        refund.refresh_from_db()
        self.assertEqual((refund.status, counts['refunded']), (states.R_REFUNDED, 1))

    @override_settings(**STAFF_SETTINGS)
    def test_reject_is_audited(self):
        refund = self.request()
        services.reject_refund(refund.pk, self.staff2)
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_REJECTED)
        self.assertTrue(AuditLog.objects.filter(action='REFUND_REJECTED').exists())

    def test_refund_webhook_with_other_amount_is_flagged(self):
        refund = self.request(source='SYSTEM')
        body = {'event_id': 'evt_r1', 'type': 'refund.succeeded', 'merchant_reference': refund.public_reference,
                'provider_reference': refund.provider_refund_reference, 'amount': '3.00', 'currency': 'USD'}
        self.assertEqual(self.webhook(body).json()['status'], 'flagged')
        refund.refresh_from_db()
        self.assertEqual(refund.status, states.R_SUBMITTED)


@fake_provider
class ReconciliationTests(PaymentsBase):
    def test_missing_webhook_is_caught_up_and_flagged_once(self):
        payment = self.make_payment('0006')
        run = services.reconcile()
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)
        self.assertEqual((run.status, run.provider_count, run.local_count), ('COMPLETED', 1, 1))
        self.assertEqual(ReconciliationCase.objects.filter(case_type='MISSING_WEBHOOK').count(), 1)
        services.reconcile()  # relancé le même jour : aucun doublon
        self.assertEqual(ReconciliationCase.objects.count(), 1)
        self.assertEqual(events_of('payments.payment_succeeded').count(), 1)

    def test_gaps_are_reported(self):
        wrong = self.make_payment('0001', amount='10.00')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=wrong.public_reference))
        FakeProviderEntry.objects.filter(merchant_reference=wrong.public_reference).update(amount=Decimal('11.00'))
        ghost = FakeProviderEntry.objects.create(
            merchant_reference='PAY-GHOST001', provider_reference='FP-GHOST', kind='PAYMENT', amount=Decimal('5.00'),
            currency='USD', status='SUCCESS', statement_date=timezone.localdate(),
        )
        failed_remote = self.make_payment('0002', amount='7.00')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=failed_remote.public_reference))
        Payment.objects.filter(pk=failed_remote.pk).update(status=states.SUCCESSFUL)  # écart local volontaire
        services.reconcile()
        types = set(ReconciliationCase.objects.values_list('case_type', flat=True))
        self.assertEqual(types, {'AMOUNT_MISMATCH', 'UNKNOWN_PROVIDER_PAYMENT', 'LOCAL_SUCCESS_PROVIDER_FAILED'})
        self.assertTrue(ghost.pk)

    def test_unreachable_provider_marks_the_run_failed(self):
        with mock.patch.object(FakeProvider, 'fetch_statement', side_effect=ProviderTimeout('x')):
            run = services.reconcile()
        self.assertEqual((run.status, run.error_code), ('FAILED', 'provider_unavailable'))

    @override_settings(**STAFF_SETTINGS)
    def test_resolving_a_case_is_audited_and_does_not_touch_the_payment(self):
        payment = self.make_payment('0007')
        deliver_entry(FakeProviderEntry.objects.get())
        case = ReconciliationCase.objects.get()
        staff = User.objects.create_superuser(email='fin@example.com', password='x', full_name='Finance')
        services.resolve_case(case.pk, staff, 'checked', 'vérifié')
        case.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((case.status, payment.status), ('RESOLVED', states.RECONCILIATION_REQUIRED))
        self.assertTrue(AuditLog.objects.filter(action='RECONCILIATION_CASE_RESOLVED').exists())
        with self.assertRaises(services.CodedAPIException):
            services.resolve_case(case.pk, staff, 'again')


@fake_provider
class StateMachineAndLedgerTests(OrderedClockMixin, PaymentsBase):
    def test_transition_table_is_closed(self):
        self.assertEqual(states.PAYMENT_TRANSITIONS[states.SUCCESSFUL], frozenset())
        for source in (states.FAILED, states.EXPIRED, states.CANCELLED):
            self.assertEqual(states.PAYMENT_TRANSITIONS[source], {states.RECONCILIATION_REQUIRED})
        for status in states.PAYMENT_STATUSES:
            self.assertIn(status, states.PAYMENT_TRANSITIONS)
            self.assertNotIn(status, states.PAYMENT_TRANSITIONS[status])

    def test_every_forbidden_transition_is_refused_by_the_service(self):
        for source in states.PAYMENT_STATUSES:
            for target in states.PAYMENT_STATUSES:
                payment = self.make_payment('0004')
                Payment.objects.filter(pk=payment.pk).update(status=source)
                _, applied = services._move(payment.pk, target, source='SYSTEM')
                self.assertEqual(applied, target in states.PAYMENT_TRANSITIONS[source], f'{source} -> {target}')

    def test_ledger_is_append_only(self):
        payment = self.make_payment('0001')
        entry = LedgerEntry.objects.filter(payment=payment).first()
        from .models import LedgerImmutable
        entry.reason_code = 'changed'
        with self.assertRaises(LedgerImmutable):
            entry.save()
        with self.assertRaises(LedgerImmutable):
            entry.delete()
        with self.assertRaises(LedgerImmutable):
            LedgerEntry.objects.filter(pk=entry.pk).update(reason_code='x')
        with self.assertRaises(LedgerImmutable):
            LedgerEntry.objects.all().delete()

    def test_every_transition_is_journaled_with_a_transition_id(self):
        payment = self.make_payment('0001')
        deliver_entry(FakeProviderEntry.objects.get())
        steps = list(LedgerEntry.objects.filter(payment=payment).order_by('created_at').values_list('from_status', 'to_status'))
        self.assertEqual(steps, [('', 'INITIATED'), ('INITIATED', 'PENDING'), ('PENDING', 'SUCCESSFUL')])
        succeeded = events_of('payments.payment_succeeded').get().payload
        self.assertTrue(LedgerEntry.objects.filter(pk=succeeded['transition_id']).exists())

    def test_cancel_only_before_submission(self):
        with mock.patch.object(services, '_submit_to_provider'):  # coupure avant tout envoi au fournisseur
            payment = self.make_payment('0001')
        services.cancel_payment(payment.pk, self.owner.pk)
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.CANCELLED)
        sent = self.make_payment('0001')
        unknown = self.make_payment('0008')  # délai dépassé : la demande a peut-être abouti
        for payment in (sent, unknown):
            with self.assertRaises(services.CodedAPIException):
                services.cancel_payment(payment.pk, self.owner.pk)
            payment.refresh_from_db()
            self.assertNotEqual(payment.status, states.CANCELLED)


class SchemaGuardTests(PaymentsBase):
    FORBIDDEN = ('balance', 'wallet', 'solde', 'percent', 'commission', 'escrow', 'sequestre', 'taux', 'rate')

    def test_no_wallet_no_commission_no_rate_in_the_schema(self):
        for model in django_apps.get_app_config('payments').get_models():
            names = [model.__name__.lower()] + [f.name.lower() for f in model._meta.get_fields()]
            for name in names:
                for word in self.FORBIDDEN:
                    self.assertNotIn(word, name, f'{model.__name__}.{name}')

    def test_money_fields_are_decimals_with_a_currency_next_to_them(self):
        from django.db.models import DecimalField, FloatField
        for model in django_apps.get_app_config('payments').get_models():
            fields = {f.name: f for f in model._meta.get_fields() if hasattr(f, 'column')}
            self.assertFalse([n for n, f in fields.items() if isinstance(f, FloatField)], model.__name__)
            if any(isinstance(f, DecimalField) for f in fields.values()):
                self.assertTrue('currency' in fields or model.__name__ in ('ProductPrice', 'PromotionPackagePrice'),
                                model.__name__)

    def test_payments_never_imports_plans_or_promotions(self):
        import ast
        import os
        base = os.path.dirname(os.path.abspath(__file__))
        for name in ('services.py', 'providers/base.py', 'providers/fake.py', 'providers/__init__.py', 'conf.py',
                     'states.py', 'staff_guard.py', 'checks.py'):
            tree = ast.parse(open(os.path.join(base, name), encoding='utf-8').read())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    text = (node.module or '') + ' ' + ' '.join(a.name for a in node.names)
                    self.assertNotIn('plans', text, name)
                    self.assertNotIn('promotions', text, name)
        # models.py : importe les modèles des objets payés EN BAS seulement (même app) ; le moteur n'en dépend pas.
        self.assertNotIn('Entitlement', open(os.path.join(base, 'services.py'), encoding='utf-8').read())

    def test_no_amount_limit_type_exists(self):
        from .models import Capability
        self.assertNotIn('AMOUNT', Capability.LIMIT_TYPES)


@fake_provider
class NoRouteChangesAStatusTests(PaymentsBase):
    def test_no_verb_on_any_route_changes_a_payment_status(self):
        from django.urls import get_resolver
        payment = self.make_payment('0004')
        before = list(Payment.objects.values_list('pk', 'status'))
        client = self.client_for(self.owner)
        urls = [
            '/api/v1/payments/payments/', f'/api/v1/payments/payments/{payment.pk}/', '/api/v1/entitlements/purchases/',
            '/api/v1/entitlements/summary/', '/api/v1/entitlements/rights/', '/api/v1/promotions/',
            f'/api/v1/payments/payments/{payment.pk}/status/', f'/api/v1/payments/payments/{payment.pk}/success/',
            f'/api/v1/payments/payments/{payment.pk}/confirm/', f'/api/v1/payments/confirm/{payment.public_reference}/',
        ]
        for url in urls:
            for verb in ('get', 'post', 'put', 'patch', 'delete'):
                payload = {'status': 'SUCCESSFUL', 'is_paid': True}
                getattr(client, verb)(url, payload, format='json')
        self.assertEqual(list(Payment.objects.values_list('pk', 'status')), before)
        # Aucune route nommée « succès », « confirmation » ou « payé » n'existe.
        names = [p.name for p in get_resolver().url_patterns if getattr(p, 'name', None)]
        self.assertFalse([n for n in names if 'success' in n or 'confirm' in n or 'paid' in n])

    def test_payment_reads_never_expose_the_phone_number(self):
        payment = self.make_payment('0004')
        body = self.client_for(self.owner).get(f'/api/v1/payments/payments/{payment.pk}/').json()
        self.assertEqual(body['msisdn_masked'], '****0004')
        self.assertNotIn('2438100', str(body))
        self.assertFalse(body['is_paid'])
        self.assertIsNone(body['receipt'])

    def test_a_stranger_gets_404_on_someone_elses_payment(self):
        payment = self.make_payment('0004')
        self.assertEqual(self.client_for(self.seller).get(f'/api/v1/payments/payments/{payment.pk}/').status_code, 404)
        self.assertEqual(self.client_for(self.owner).get(f'/api/v1/payments/payments/{payment.pk}/').status_code, 200)

    def test_receipt_only_when_paid_and_never_called_an_invoice(self):
        payment = self.make_payment('0004')
        self.webhook(self.event_body(payment))
        body = self.client_for(self.owner).get(f'/api/v1/payments/payments/{payment.pk}/').json()
        self.assertTrue(body['is_paid'])
        self.assertEqual(body['receipt']['title'], 'RECEIPT')
        self.assertNotIn('commission', str(body).lower())

    def test_success_without_amount_or_currency_is_never_accepted(self):
        for missing in ('amount', 'currency'):
            with self.subTest(missing):
                payment = self.make_payment('0004')
                body = self.event_body(payment)
                body.pop(missing)
                self.assertEqual(self.webhook(body).json()['status'], 'flagged')
                payment.refresh_from_db()
                self.assertEqual(payment.status, states.RECONCILIATION_REQUIRED)

    def test_third_party_funds_are_refused_without_direct_payout(self):
        from .models import PurposeSwitch
        PurposeSwitch.objects.filter(purpose_type='ticket').update(enabled=True)
        # Le faux fournisseur SIMULE le reversement direct ; tout fournisseur qui ne le déclare pas reste refusé.
        with mock.patch.object(FakeProvider, 'supports_merchant_payout', False):
            for purpose in states.DIRECT_PAYOUT_PURPOSES:
                PurposeSwitch.objects.filter(purpose_type=purpose).update(enabled=True)
                with self.assertRaises(services.PaymentsDisabled):
                    self.make_payment(purpose_type=purpose)
        self.assertFalse(Payment.objects.filter(purpose_type__in=states.DIRECT_PAYOUT_PURPOSES).exists())
        # Même avec la capacité, un fonds destiné à un tiers exige un bénéficiaire désigné.
        with self.assertRaises(ValueError):
            self.make_payment(purpose_type='ticket')

    def test_unreachable_payment_is_polled_again(self):
        payment = self.make_payment('0001')
        Payment.objects.filter(pk=payment.pk).update(expires_at=timezone.now() - timezone.timedelta(minutes=1))
        with mock.patch.object(FakeProvider, 'fetch_status', side_effect=ProviderTimeout('x')):
            services.expire_due_payments()
        services.expire_due_payments()
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)

    def test_settings_changes_in_the_back_office_are_audited(self):
        staff = User.objects.create_superuser(email='admin@example.com', password='x', full_name='Admin')
        self.client.force_login(staff)
        from .models import PurposeSwitch
        switch = PurposeSwitch.objects.get(purpose_type='plan')
        response = self.client.post(f'/admin/payments/purposeswitch/{switch.pk}/change/', {'purpose_type': 'plan'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action='SETTINGS_CHANGED', actor=staff).exists())

    def test_published_version_prices_are_read_only_in_the_back_office(self):
        from django.contrib import admin as django_admin
        from django.test import RequestFactory
        from .models import ProductVersion
        request = RequestFactory().get('/')
        request.user = User.objects.create_superuser(email='admin2@example.com', password='x', full_name='Admin')
        published = ProductVersion.objects.filter(status='PUBLISHED').first()
        for inline in django_admin.site._registry[ProductVersion].get_inline_instances(request):
            self.assertFalse(inline.has_change_permission(request, published))

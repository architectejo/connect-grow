"""`get_refund_summary` (ECA-05-P) : lecture seule du résumé des remboursements d'un paiement, pour un autre module.

Les lignes sont créées directement (lecture pure, indépendante de la machine à états), avec des horodatages explicites :
l'horloge Windows a une résolution d'environ 15 ms. Une dernière classe passe par le vrai parcours (faux fournisseur) pour
vérifier l'accord du résumé avec l'événement `payments.refund_changed`.
"""
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.platform_core.models import OutboxEvent

from . import services, states
from .models import FakeProviderEntry, Payment, Refund
from .providers.fake import deliver_entry
from .tests_support import PaymentsBase, fake_provider

BASE = datetime(2026, 12, 1, 10, 0, tzinfo=dt_timezone.utc)
SUMMARY_KEYS = {
    'payment_id', 'currency', 'paid_amount', 'refunded_amount', 'pending_amount', 'scope', 'latest_status', 'refunds',
}
REFUND_KEYS = {'reference', 'status', 'amount', 'currency', 'created_at', 'refunded_at'}
SECRET_NOTE = 'Note interne confidentielle du personnel financier'


def make_payment(total='12.00', currency='USD', fee='0.00'):
    total, fee = Decimal(total), Decimal(fee)
    return Payment.objects.create(
        idempotency_key=f'pay-{uuid.uuid4().hex}', request_fingerprint='0' * 64, payer_id=uuid.uuid4(),
        payer_context_type='USER', payer_context_id=uuid.uuid4(), purpose_type='ticket', purpose_id=uuid.uuid4(),
        item_amount=total - fee, provider_fee=fee, total_amount=total, currency=currency, method='MPESA',
        msisdn_last4='4321', provider='fake', provider_reference=f'prov-pay-{uuid.uuid4().hex}', status=states.SUCCESSFUL,
        expires_at=BASE + timedelta(minutes=30), confirmed_at=BASE,
    )


def add_refund(payment, amount, status, minute):
    """Remboursement créé à `BASE + minute` (horodatage explicite ; `created_at` est en `auto_now_add`)."""
    refund = Refund.objects.create(
        payment=payment, amount=Decimal(amount), currency=payment.currency, status=status,
        reason_code='customer_request', notes=SECRET_NOTE, source=Refund.SOURCE_STAFF, requested_by_id=uuid.uuid4(),
        approved_by_id=uuid.uuid4(), idempotency_key=f'rfd-{uuid.uuid4().hex}',
        provider_refund_reference=f'prov-rfd-{uuid.uuid4().hex}',
        refunded_at=BASE + timedelta(minutes=minute, seconds=30) if status == states.R_REFUNDED else None,
    )
    Refund.objects.filter(pk=refund.pk).update(created_at=BASE + timedelta(minutes=minute))
    refund.refresh_from_db()
    return refund


class RefundSummaryTests(TestCase):
    def setUp(self):
        self.payment = make_payment('12.00')

    def summary(self, payment=None):
        return services.get_refund_summary((payment or self.payment).pk)

    def test_payment_without_refund(self):
        self.assertEqual(self.summary(), {
            'payment_id': str(self.payment.pk), 'currency': 'USD', 'paid_amount': '12.00', 'refunded_amount': '0.00',
            'pending_amount': '0.00', 'scope': 'none', 'latest_status': None, 'refunds': [],
        })

    def test_partial_refund_confirmed(self):
        refund = add_refund(self.payment, '5.00', states.R_REFUNDED, 1)
        summary = self.summary()
        self.assertEqual(
            (summary['scope'], summary['refunded_amount'], summary['pending_amount'], summary['latest_status']),
            ('partial', '5.00', '0.00', states.R_REFUNDED),
        )
        self.assertEqual(summary['refunds'], [{
            'reference': refund.public_reference, 'status': states.R_REFUNDED, 'amount': '5.00', 'currency': 'USD',
            'created_at': BASE + timedelta(minutes=1), 'refunded_at': BASE + timedelta(minutes=1, seconds=30),
        }])

    def test_total_refund_single_and_cumulative(self):
        add_refund(self.payment, '12.00', states.R_REFUNDED, 1)
        self.assertEqual((self.summary()['scope'], self.summary()['refunded_amount']), ('total', '12.00'))

        other = make_payment('12.00')
        add_refund(other, '7.00', states.R_REFUNDED, 1)
        self.assertEqual(self.summary(other)['scope'], 'partial')
        add_refund(other, '5.00', states.R_REFUNDED, 2)
        self.assertEqual((self.summary(other)['scope'], self.summary(other)['refunded_amount']), ('total', '12.00'))

    def test_only_refunded_counts_as_refunded_and_open_requests_as_pending(self):
        add_refund(self.payment, '2.00', states.R_REFUNDED, 1)
        add_refund(self.payment, '3.00', states.R_FAILED, 2)
        add_refund(self.payment, '1.00', states.R_REJECTED, 3)
        add_refund(self.payment, '0.50', states.R_CANCELLED, 4)
        add_refund(self.payment, '1.00', states.R_REQUESTED, 5)
        add_refund(self.payment, '1.50', states.R_APPROVED, 6)
        add_refund(self.payment, '0.25', states.R_SUBMITTED, 7)
        summary = self.summary()
        self.assertEqual(summary['refunded_amount'], '2.00')  # ni FAILED, ni REJECTED, ni CANCELLED
        self.assertEqual(summary['pending_amount'], '2.75')  # 1.00 + 1.50 + 0.25
        self.assertEqual(summary['scope'], 'partial')
        self.assertEqual(len(summary['refunds']), 7)  # tous listés, même ceux qui ne comptent nulle part

    def test_an_open_request_alone_is_not_a_refund(self):
        add_refund(self.payment, '12.00', states.R_SUBMITTED, 1)  # transmis, pas confirmé (règle 7)
        summary = self.summary()
        self.assertEqual(
            (summary['scope'], summary['refunded_amount'], summary['pending_amount'], summary['latest_status']),
            ('none', '0.00', '12.00', states.R_SUBMITTED),
        )

    def test_latest_status_and_order_follow_created_at_not_insertion(self):
        oldest = add_refund(self.payment, '2.00', states.R_REFUNDED, 10)
        newest = add_refund(self.payment, '3.00', states.R_FAILED, 30)
        middle = add_refund(self.payment, '1.00', states.R_REQUESTED, 20)
        summary = self.summary()
        self.assertEqual(summary['latest_status'], states.R_FAILED)
        self.assertEqual(
            [r['reference'] for r in summary['refunds']],
            [newest.public_reference, middle.public_reference, oldest.public_reference],
        )
        self.assertEqual(
            [r['created_at'] for r in summary['refunds']],
            [BASE + timedelta(minutes=m) for m in (30, 20, 10)],
        )
        self.assertEqual([r['refunded_at'] for r in summary['refunds']],
                         [None, None, BASE + timedelta(minutes=10, seconds=30)])

    def test_unknown_or_malformed_identifier_returns_none(self):
        with self.assertNumQueries(1):
            self.assertIsNone(services.get_refund_summary(uuid.uuid4()))
        with self.assertNumQueries(1):
            self.assertIsNone(services.get_refund_summary(str(uuid.uuid4())))
        for bad in ('pas-un-uuid', '', None, 12345, '12.00', b'\x00', object(), str(self.payment.pk) + 'x'):
            with self.subTest(bad=bad), self.assertNumQueries(0):
                self.assertIsNone(services.get_refund_summary(bad))

    def test_identifier_as_uuid_or_string(self):
        expected = self.summary()
        self.assertEqual(services.get_refund_summary(str(self.payment.pk)), expected)
        self.assertEqual(services.get_refund_summary(str(self.payment.pk).upper()), expected)
        self.assertEqual(services.get_refund_summary(self.payment.pk.hex), expected)

    def test_exact_keys_and_no_personal_or_internal_data(self):
        refunds = [add_refund(self.payment, '2.00', status, minute)
                   for minute, status in enumerate((states.R_REFUNDED, states.R_REQUESTED, states.R_FAILED), start=1)]
        summary = self.summary()
        self.assertEqual(set(summary), SUMMARY_KEYS)
        for entry in summary['refunds']:
            self.assertEqual(set(entry), REFUND_KEYS)
        text = repr(summary)
        forbidden = [SECRET_NOTE, 'customer_request', self.payment.provider_reference, self.payment.idempotency_key,
                     str(self.payment.payer_id), str(self.payment.payer_context_id), str(self.payment.purpose_id)]
        for refund in refunds:
            forbidden += [str(refund.requested_by_id), str(refund.approved_by_id), refund.provider_refund_reference,
                          refund.idempotency_key, str(refund.pk)]
        for value in forbidden:
            with self.subTest(value=value):
                self.assertNotIn(value, text)

    def test_paid_amount_is_the_refundable_total_including_provider_fee(self):
        payment = make_payment('10.50', fee='0.50')  # montant de l'objet 10.00 + frais 0.50
        add_refund(payment, '10.00', states.R_REFUNDED, 1)
        summary = self.summary(payment)
        self.assertEqual((summary['paid_amount'], summary['scope']), ('10.50', 'partial'))
        add_refund(payment, '0.50', states.R_REFUNDED, 2)  # plafond de `request_refund` : total_amount
        self.assertEqual((self.summary(payment)['refunded_amount'], self.summary(payment)['scope']), ('10.50', 'total'))

    def test_cdf_amounts_keep_currency_and_two_decimals(self):
        payment = make_payment('25000.00', currency='CDF')
        add_refund(payment, '10000', states.R_REFUNDED, 1)
        add_refund(payment, '2500', states.R_APPROVED, 2)
        summary = self.summary(payment)
        self.assertEqual(
            (summary['currency'], summary['paid_amount'], summary['refunded_amount'], summary['pending_amount']),
            ('CDF', '25000.00', '10000.00', '2500.00'),
        )
        self.assertEqual([(r['amount'], r['currency']) for r in summary['refunds']],
                         [('2500.00', 'CDF'), ('10000.00', 'CDF')])

    def test_bounded_queries_and_read_only(self):
        statuses = (states.R_REFUNDED, states.R_REQUESTED, states.R_FAILED, states.R_SUBMITTED, states.R_REJECTED)
        for count in (0, 1, 5):
            with self.subTest(refunds=count):
                payment = make_payment('20.00')
                for minute in range(count):
                    add_refund(payment, '1.00', statuses[minute], minute)
                before = (list(Payment.objects.filter(pk=payment.pk).values()),
                          list(Refund.objects.filter(payment=payment).order_by('pk').values()))
                outbox_before = OutboxEvent.objects.count()
                with CaptureQueriesContext(connection) as captured, self.assertNumQueries(2):
                    summary = services.get_refund_summary(payment.pk)
                self.assertEqual(len(summary['refunds']), count)
                for query in captured.captured_queries:
                    self.assertTrue(query['sql'].lstrip().upper().startswith('SELECT'), query['sql'])
                after = (list(Payment.objects.filter(pk=payment.pk).values()),
                         list(Refund.objects.filter(payment=payment).order_by('pk').values()))
                self.assertEqual(before, after)
                self.assertEqual(OutboxEvent.objects.count(), outbox_before)


@fake_provider
class RefundSummaryThroughTheRealFlowTests(PaymentsBase):
    """Parcours réel : paiement confirmé par webhook signé, remboursements SYSTEM transmis puis confirmés par
    interrogation du fournisseur. Le résumé doit dire la même chose que l'événement `payments.refund_changed`."""

    def test_summary_matches_the_refund_events(self):
        payment = self.make_payment('0001', amount='10.00')
        self.assertEqual(services.get_refund_summary(payment.pk)['scope'], 'none')
        deliver_entry(FakeProviderEntry.objects.get(kind='PAYMENT'))
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)

        def refund(amount):
            return services.request_refund(payment.pk, amount, 'customer_request', source=Refund.SOURCE_SYSTEM,
                                           requested_by_id=None, idempotency_key=self.key())

        first = refund('4.00')
        self.assertEqual(first.status, states.R_SUBMITTED)
        summary = services.get_refund_summary(payment.pk)
        self.assertEqual((summary['scope'], summary['pending_amount'], summary['latest_status']),
                         ('none', '4.00', states.R_SUBMITTED))

        self.assertEqual(services.poll_refunds()['refunded'], 1)
        self.assert_matches_refunded_event(payment, first, 'partial', '4.00')

        Refund.objects.filter(pk=first.pk).update(created_at=Refund.objects.get(pk=first.pk).created_at
                                                  - timedelta(minutes=5))  # ordre explicite (horloge Windows)
        second = refund('6.00')
        self.assertEqual(services.poll_refunds()['refunded'], 1)
        summary = self.assert_matches_refunded_event(payment, second, 'total', '10.00')
        self.assertEqual([r['reference'] for r in summary['refunds']], [second.public_reference, first.public_reference])
        self.assertEqual(summary['latest_status'], states.R_REFUNDED)

    def assert_matches_refunded_event(self, payment, refund, scope, refunded):
        """Compare le résumé à l'événement REFUNDED de `refund` (choisi par agrégat et statut, pas par horodatage)."""
        summary = services.get_refund_summary(payment.pk)
        events = [e for e in OutboxEvent.objects.filter(event_type='payments.refund_changed', aggregate_id=refund.pk)
                  if e.payload['refund_status'] == states.R_REFUNDED]
        self.assertEqual(len(events), 1)
        payload = events[0].payload
        self.assertEqual((summary['scope'], summary['refunded_amount'], summary['pending_amount']),
                         (scope, refunded, '0.00'))
        # Valeurs comparées en décimal : l'événement publie `cumulative_refunded` sans quantification (« 4 » sur SQLite).
        self.assertEqual(Decimal(summary['refunded_amount']), Decimal(payload['cumulative_refunded']))
        self.assertEqual(Decimal(summary['paid_amount']), Decimal(payload['payment_total']))
        self.assertEqual(summary['scope'] == 'total', payload['is_full'])
        return summary

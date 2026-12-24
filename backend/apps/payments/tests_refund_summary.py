"""`get_refund_summary` et `get_refund_summaries` (ECA-05-P) : lecture seule du résumé des remboursements d'un ou de
plusieurs paiements, pour un autre module ; arrondi de `_cumulative` (payload de `payments.refund_changed`, montant
calculé par `open_refund_request`).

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
    'payment_id', 'currency', 'is_paid', 'paid_amount', 'refunded_amount', 'pending_amount', 'scope', 'latest_status',
    'refunds',
}
REFUND_KEYS = {'reference', 'status', 'amount', 'currency', 'created_at', 'refunded_at'}
SECRET_NOTE = 'Note interne confidentielle du personnel financier'
UNPAID_STATUSES = tuple(status for status in states.PAYMENT_STATUSES if status != states.SUCCESSFUL)
MALFORMED = ('pas-un-uuid', '', None, 12345, '12.00', b'\x00', object())


def make_payment(total='12.00', currency='USD', fee='0.00', status=states.SUCCESSFUL):
    total, fee = Decimal(total), Decimal(fee)
    return Payment.objects.create(
        idempotency_key=f'pay-{uuid.uuid4().hex}', request_fingerprint='0' * 64, payer_id=uuid.uuid4(),
        payer_context_type='USER', payer_context_id=uuid.uuid4(), purpose_type='ticket', purpose_id=uuid.uuid4(),
        item_amount=total - fee, provider_fee=fee, total_amount=total, currency=currency, method='MPESA',
        msisdn_last4='4321', provider='fake', provider_reference=f'prov-pay-{uuid.uuid4().hex}', status=status,
        expires_at=BASE + timedelta(minutes=30), confirmed_at=BASE if status == states.SUCCESSFUL else None,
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


def unpaid_summary(payment):
    return {
        'payment_id': str(payment.pk), 'currency': payment.currency, 'is_paid': False, 'paid_amount': '0.00',
        'refunded_amount': '0.00', 'pending_amount': '0.00', 'scope': 'none', 'latest_status': None, 'refunds': [],
    }


class RefundSummaryTests(TestCase):
    def setUp(self):
        self.payment = make_payment('12.00')

    def summary(self, payment=None):
        return services.get_refund_summary((payment or self.payment).pk)

    def test_payment_without_refund(self):
        self.assertEqual(self.summary(), {
            'payment_id': str(self.payment.pk), 'currency': 'USD', 'is_paid': True, 'paid_amount': '12.00',
            'refunded_amount': '0.00', 'pending_amount': '0.00', 'scope': 'none', 'latest_status': None, 'refunds': [],
        })

    def test_unpaid_payment_has_nothing_paid(self):
        """FAILED, EXPIRED, PENDING (et INITIATED, CANCELLED, RECONCILIATION_REQUIRED) : rien n'a été encaissé."""
        self.assertLessEqual({states.FAILED, states.EXPIRED, states.PENDING}, set(UNPAID_STATUSES))
        for status in UNPAID_STATUSES:
            with self.subTest(status=status):
                payment = make_payment('12.00', status=status)
                with self.assertNumQueries(2):
                    summary = self.summary(payment)
                self.assertEqual(summary, unpaid_summary(payment))

    def test_is_paid_follows_the_current_payment_status(self):
        payment = make_payment('12.00', status=states.RECONCILIATION_REQUIRED)
        summary = self.summary(payment)
        self.assertEqual((summary['is_paid'], summary['paid_amount']), (False, '0.00'))
        Payment.objects.filter(pk=payment.pk).update(status=states.SUCCESSFUL, confirmed_at=BASE)  # cas résolu
        summary = self.summary(payment)
        self.assertEqual((summary['is_paid'], summary['paid_amount'], summary['scope']), (True, '12.00', 'none'))

    def test_partial_refund_confirmed(self):
        refund = add_refund(self.payment, '5.00', states.R_REFUNDED, 1)
        summary = self.summary()
        self.assertEqual(
            (summary['is_paid'], summary['scope'], summary['refunded_amount'], summary['pending_amount'],
             summary['latest_status']),
            (True, 'partial', '5.00', '0.00', states.R_REFUNDED),
        )
        self.assertEqual(summary['refunds'], [{
            'reference': refund.public_reference, 'status': states.R_REFUNDED, 'amount': '5.00', 'currency': 'USD',
            'created_at': BASE + timedelta(minutes=1), 'refunded_at': BASE + timedelta(minutes=1, seconds=30),
        }])

    def test_total_refund_single_and_cumulative(self):
        add_refund(self.payment, '12.00', states.R_REFUNDED, 1)
        summary = self.summary()
        self.assertEqual((summary['scope'], summary['refunded_amount']), ('total', '12.00'))

        other = make_payment('12.00')
        add_refund(other, '7.00', states.R_REFUNDED, 1)
        self.assertEqual(self.summary(other)['scope'], 'partial')
        add_refund(other, '5.00', states.R_REFUNDED, 2)
        summary = self.summary(other)
        self.assertEqual((summary['scope'], summary['refunded_amount']), ('total', '12.00'))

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

    def test_same_created_at_is_ordered_by_identifier_arbitrary_but_stable(self):
        same_instant = [add_refund(self.payment, amount, status, 5) for amount, status in
                        (('1.00', states.R_FAILED), ('2.00', states.R_REFUNDED), ('3.00', states.R_REQUESTED))]
        expected = sorted(same_instant, key=lambda refund: refund.pk, reverse=True)
        summary = self.summary()
        self.assertEqual([r['reference'] for r in summary['refunds']], [r.public_reference for r in expected])
        self.assertEqual(summary['latest_status'], expected[0].status)
        self.assertEqual(self.summary(), summary)  # même ordre d'un appel à l'autre

    def test_two_payments_are_isolated(self):
        """Les remboursements de l'autre paiement, plus récents, ne doivent fuir ni dans les montants, ni dans la
        liste, ni dans `latest_status`."""
        other = make_payment('30.00', currency='CDF')
        bare = make_payment('8.00')
        mine = [add_refund(self.payment, '5.00', states.R_REFUNDED, 1),
                add_refund(self.payment, '1.00', states.R_REQUESTED, 2)]
        theirs = [add_refund(other, '30.00', states.R_REFUNDED, 3), add_refund(other, '4.00', states.R_FAILED, 4)]
        singles = {payment.pk: self.summary(payment) for payment in (self.payment, other, bare)}

        summary = singles[self.payment.pk]
        self.assertEqual([r['reference'] for r in summary['refunds']], [r.public_reference for r in reversed(mine)])
        self.assertEqual(
            (summary['currency'], summary['refunded_amount'], summary['pending_amount'], summary['scope'],
             summary['latest_status']),
            ('USD', '5.00', '1.00', 'partial', states.R_REQUESTED),
        )
        summary = singles[other.pk]
        self.assertEqual([r['reference'] for r in summary['refunds']], [r.public_reference for r in reversed(theirs)])
        self.assertEqual(
            (summary['currency'], summary['refunded_amount'], summary['pending_amount'], summary['scope'],
             summary['latest_status']),
            ('CDF', '30.00', '0.00', 'total', states.R_FAILED),
        )
        summary = singles[bare.pk]
        self.assertEqual((summary['refunds'], summary['scope'], summary['latest_status']), ([], 'none', None))

        grouped = services.get_refund_summaries(list(singles))
        self.assertEqual(grouped, {str(pk): summary for pk, summary in singles.items()})

    def test_unknown_or_malformed_identifier_returns_none(self):
        with self.assertNumQueries(1):
            self.assertIsNone(services.get_refund_summary(uuid.uuid4()))
        with self.assertNumQueries(1):
            self.assertIsNone(services.get_refund_summary(str(uuid.uuid4())))
        for bad in (*MALFORMED, str(self.payment.pk) + 'x'):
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
        summary = self.summary(payment)
        self.assertEqual((summary['refunded_amount'], summary['scope']), ('10.50', 'total'))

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


class RefundSummariesTests(TestCase):
    """`get_refund_summaries` : même forme que `get_refund_summary`, deux requêtes au total."""

    STATUSES = (states.R_REFUNDED, states.R_REQUESTED, states.R_FAILED, states.R_SUBMITTED, states.R_REJECTED)

    def test_two_queries_whatever_the_number_of_payments(self):
        for count in (1, 5):
            with self.subTest(payments=count):
                payments = [make_payment(f'{10 + index}.00') for index in range(count)]
                for index, payment in enumerate(payments):
                    for minute in range(index + 1):  # 1 à 5 remboursements par paiement
                        add_refund(payment, '1.00', self.STATUSES[minute], minute)
                outbox_before = OutboxEvent.objects.count()
                with CaptureQueriesContext(connection) as captured, self.assertNumQueries(2):
                    result = services.get_refund_summaries([payment.pk for payment in payments])
                for query in captured.captured_queries:
                    self.assertTrue(query['sql'].lstrip().upper().startswith('SELECT'), query['sql'])
                self.assertEqual(OutboxEvent.objects.count(), outbox_before)
                self.assertEqual(set(result), {str(payment.pk) for payment in payments})
                for index, payment in enumerate(payments):
                    summary = result[str(payment.pk)]
                    self.assertEqual(set(summary), SUMMARY_KEYS)
                    self.assertEqual(len(summary['refunds']), index + 1)
                    self.assertEqual(summary, services.get_refund_summary(payment.pk))

    def test_accepts_any_collection_of_identifiers(self):
        payments = [make_payment('12.00') for _ in range(3)]
        expected = {str(payment.pk): services.get_refund_summary(payment.pk) for payment in payments}
        for ids in ([p.pk for p in payments], tuple(str(p.pk) for p in payments), {p.pk.hex for p in payments},
                    (str(p.pk).upper() for p in payments)):
            with self.subTest(ids=type(ids).__name__), self.assertNumQueries(2):
                self.assertEqual(services.get_refund_summaries(ids), expected)

    def test_malformed_and_unknown_identifiers_are_absent(self):
        payment = make_payment('12.00')
        add_refund(payment, '2.00', states.R_REFUNDED, 1)
        ids = [payment.pk, uuid.uuid4(), str(uuid.uuid4()), *MALFORMED, str(payment.pk) + 'x']
        with self.assertNumQueries(2):
            result = services.get_refund_summaries(ids)
        self.assertEqual(result, {str(payment.pk): services.get_refund_summary(payment.pk)})

    def test_no_valid_identifier_means_no_query(self):
        for ids in ([], (), set(), list(MALFORMED), (value for value in ('x', 'y'))):
            with self.subTest(ids=ids), self.assertNumQueries(0):
                self.assertEqual(services.get_refund_summaries(ids), {})
        with self.assertNumQueries(1):  # bien formés mais inconnus : la seconde requête est inutile
            self.assertEqual(services.get_refund_summaries([uuid.uuid4(), str(uuid.uuid4())]), {})

    def test_keys_are_canonical_and_duplicates_merged(self):
        payment = make_payment('12.00')
        pk = payment.pk
        with self.assertNumQueries(2):
            result = services.get_refund_summaries([str(pk).upper(), pk.hex, pk, str(pk)])
        self.assertEqual(list(result), [str(pk)])
        self.assertEqual(result[str(pk)]['payment_id'], str(pk))

    def test_a_lone_identifier_is_refused(self):
        payment = make_payment('12.00')
        for lone in (payment.pk, str(payment.pk), payment.pk.hex, str(payment.pk).encode()):
            with self.subTest(lone=lone), self.assertNumQueries(0), self.assertRaises(TypeError):
                services.get_refund_summaries(lone)

    def test_paid_and_unpaid_payments_together(self):
        paid = make_payment('12.00')
        add_refund(paid, '12.00', states.R_REFUNDED, 1)
        unpaid = [make_payment('12.00', status=status) for status in (states.FAILED, states.EXPIRED, states.PENDING)]
        with self.assertNumQueries(2):
            result = services.get_refund_summaries([paid.pk, *(payment.pk for payment in unpaid)])
        summary = result[str(paid.pk)]
        self.assertEqual((summary['is_paid'], summary['paid_amount'], summary['scope']), (True, '12.00', 'total'))
        for payment in unpaid:
            with self.subTest(status=payment.status):
                self.assertEqual(result[str(payment.pk)], unpaid_summary(payment))


class CumulativeIsRoundedTests(TestCase):
    """`_cumulative` rend deux décimales quelle que soit la base (sur SQLite, `Sum` donne « 4 » ou
    « 0.300000000000000 »)."""

    def test_cumulative_has_two_decimals(self):
        payment = make_payment('12.00')
        self.assertEqual(str(services._cumulative(payment)), '0.00')
        add_refund(payment, '0.10', states.R_REFUNDED, 1)
        add_refund(payment, '0.20', states.R_REFUNDED, 2)
        self.assertEqual(str(services._cumulative(payment, (states.R_REFUNDED,))), '0.30')
        other = make_payment('12.00')
        add_refund(other, '4.00', states.R_REFUNDED, 1)
        self.assertEqual(str(services._cumulative(other, (states.R_REFUNDED,))), '4.00')

    def test_open_refund_request_amount_has_two_decimals(self):
        payment = make_payment('12.00')
        add_refund(payment, '0.10', states.R_REFUNDED, 1)
        add_refund(payment, '0.20', states.R_REFUNDED, 2)
        refund = services.open_refund_request(payment.pk, reason_code='event_cancelled',
                                              idempotency_key=f'rfd-{uuid.uuid4().hex}')
        self.assertEqual(str(refund.amount), '11.70')  # 12.00 - (0.10 + 0.20), pas « 11.700000000000000 »
        refund.refresh_from_db()
        self.assertEqual((refund.status, str(refund.amount)), (states.R_REQUESTED, '11.70'))
        summary = services.get_refund_summary(payment.pk)
        self.assertEqual((summary['refunded_amount'], summary['pending_amount']), ('0.30', '11.70'))


@fake_provider
class RefundSummaryThroughTheRealFlowTests(PaymentsBase):
    """Parcours réel : paiement confirmé par webhook signé, remboursements SYSTEM transmis puis confirmés par
    interrogation du fournisseur. Le résumé doit dire la même chose que l'événement `payments.refund_changed`."""

    def paid_payment(self, amount):
        payment = self.make_payment('0001', amount=amount)
        summary = services.get_refund_summary(payment.pk)
        self.assertEqual((summary['is_paid'], summary['paid_amount'], summary['scope']), (False, '0.00', 'none'))
        deliver_entry(FakeProviderEntry.objects.get(kind='PAYMENT'))
        payment.refresh_from_db()
        self.assertEqual(payment.status, states.SUCCESSFUL)
        return payment

    def system_refund(self, payment, amount):
        return services.request_refund(payment.pk, amount, 'customer_request', source=Refund.SOURCE_SYSTEM,
                                       requested_by_id=None, idempotency_key=self.key())

    def test_summary_matches_the_refund_events(self):
        payment = self.paid_payment('10.00')
        first = self.system_refund(payment, '4.00')
        self.assertEqual(first.status, states.R_SUBMITTED)
        summary = services.get_refund_summary(payment.pk)
        self.assertEqual((summary['is_paid'], summary['scope'], summary['pending_amount'], summary['latest_status']),
                         (True, 'none', '4.00', states.R_SUBMITTED))

        self.assertEqual(services.poll_refunds()['refunded'], 1)
        self.assert_matches_refunded_event(payment, first, 'partial', '4.00')

        Refund.objects.filter(pk=first.pk).update(created_at=Refund.objects.get(pk=first.pk).created_at
                                                  - timedelta(minutes=5))  # ordre explicite (horloge Windows)
        second = self.system_refund(payment, '6.00')
        self.assertEqual(services.poll_refunds()['refunded'], 1)
        summary = self.assert_matches_refunded_event(payment, second, 'total', '10.00')
        self.assertEqual([r['reference'] for r in summary['refunds']], [second.public_reference, first.public_reference])
        self.assertEqual(summary['latest_status'], states.R_REFUNDED)

    def test_event_cumulative_is_rounded_to_cents(self):
        """0.10 + 0.20 : le payload publie « 0.30 » (et non « 0.300000000000000 » sur SQLite)."""
        payment = self.paid_payment('10.00')
        first = self.system_refund(payment, '0.10')
        self.assertEqual(services.poll_refunds()['refunded'], 1)
        self.assertEqual(self.refunded_payload(first)['cumulative_refunded'], '0.10')
        Refund.objects.filter(pk=first.pk).update(created_at=Refund.objects.get(pk=first.pk).created_at
                                                  - timedelta(minutes=5))  # ordre explicite (horloge Windows)
        second = self.system_refund(payment, '0.20')
        self.assertEqual(services.poll_refunds()['refunded'], 1)
        self.assert_matches_refunded_event(payment, second, 'partial', '0.30')
        self.assertEqual(self.refunded_payload(second)['is_full'], False)

    def refunded_payload(self, refund):
        """Payload de l'événement REFUNDED de `refund` (choisi par agrégat et statut, pas par horodatage)."""
        events = [e for e in OutboxEvent.objects.filter(event_type='payments.refund_changed', aggregate_id=refund.pk)
                  if e.payload['refund_status'] == states.R_REFUNDED]
        self.assertEqual(len(events), 1)
        return events[0].payload

    def assert_matches_refunded_event(self, payment, refund, scope, refunded):
        """Compare le résumé à l'événement REFUNDED de `refund`."""
        summary = services.get_refund_summary(payment.pk)
        payload = self.refunded_payload(refund)
        self.assertEqual((summary['scope'], summary['refunded_amount'], summary['pending_amount']),
                         (scope, refunded, '0.00'))
        # Chaînes identiques : `cumulative_refunded` est arrondi au centime comme le résumé, quelle que soit la base.
        self.assertEqual(summary['refunded_amount'], payload['cumulative_refunded'])
        self.assertEqual(Decimal(summary['paid_amount']), Decimal(payload['payment_total']))
        self.assertEqual(summary['scope'] == 'total', payload['is_full'])
        return summary

"""R-BACK-2 : obligations ouvertes qui retiennent la fermeture d'une organisation (registre ADR 0011 §6.4)."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.campaigns.models import Campaign
from apps.events.models import Event, Ticket, TicketOrder, TicketType
from apps.identity import services as identity_services
from apps.identity.tests_lifecycle_closure import LifecycleBase
from apps.payments import states
from apps.payments.models import Payment, Refund
from apps.subscriptions.models import Subscription, SubscriptionPlan

from apps.common.contexts import CONTEXT_ORGANIZATION as ORG  # noqa: E402


class ClosureObligationsTests(LifecycleBase):
    def obligations(self):
        return identity_services.open_closure_obligations(self.org)

    def test_no_obligation_means_closure_is_accepted(self):
        self.assertEqual(self.obligations(), [])
        outcome = self.close()
        self.assertEqual(outcome.organization.lifecycle_status, 'ARCHIVED')

    def assert_blocks(self, code):
        self.assertEqual(self.obligations(), [code])
        outcome = self.close()
        self.assertEqual(outcome.organization.lifecycle_status, 'CLOSING')
        self.assertEqual(outcome.pending_obligations, [code])

    def test_tickets_sold(self):
        now = timezone.now()
        event = Event.objects.create(
            organizer_context_type=ORG, organizer_context_id=self.org.pk, created_by_id=self.owner.pk, title='Concert',
            description='d', city_id=uuid.uuid4(), venue_name='Salle', starts_at=now + timedelta(days=5),
            ends_at=now + timedelta(days=5, hours=3), status=Event.PUBLISHED)
        kind = TicketType.objects.create(event=event, name='Std', price=Decimal('5'), currency='USD', quota=10)
        order = TicketOrder.objects.create(
            event=event, ticket_type=kind, buyer_id=uuid.uuid4(), quantity=1, unit_price=5, total_amount=5,
            currency='USD', status=TicketOrder.CONFIRMED, idempotency_key='k1')
        ticket = Ticket.objects.create(order=order, sequence=1, event=event, ticket_type=kind, holder_id=order.buyer_id)
        self.assert_blocks('tickets_sold')
        Event.objects.filter(pk=event.pk).update(status=Event.CANCELLED)  # événement annulé : plus d'obligation
        self.assertEqual(self.obligations(), [])
        Event.objects.filter(pk=event.pk).update(status=Event.PUBLISHED, ends_at=now - timedelta(hours=1))
        self.assertEqual(self.obligations(), [])  # événement terminé
        Ticket.objects.filter(pk=ticket.pk).update(status=Ticket.USED)
        self.assertEqual(self.obligations(), [])

    def test_subscriptions_active(self):
        plan = SubscriptionPlan.objects.create(
            owner_context_type=ORG, owner_context_id=self.org.pk, created_by_id=self.owner.pk, name='Mensuel',
            price=Decimal('10'), currency='USD')
        sub = Subscription.objects.create(
            plan=plan, subscriber_id=uuid.uuid4(), price=Decimal('10'), currency='USD', period='MONTHLY',
            status=Subscription.ACTIVE)
        self.assert_blocks('subscriptions_active')
        Subscription.objects.filter(pk=sub.pk).update(status=Subscription.CANCELLED)
        self.assertEqual(self.obligations(), [])

    def test_campaigns_running(self):
        campaign = Campaign.objects.create(
            organization_id=self.org.pk, created_by_id=self.owner.pk, title='Puits', description='d', funds_use='f',
            goal_amount=Decimal('100'), currency='USD', ends_at=timezone.now() + timedelta(days=9),
            status=Campaign.ACTIVE)
        self.assert_blocks('campaigns_running')
        Campaign.objects.filter(pk=campaign.pk).update(status=Campaign.CLOSED)
        self.assertEqual(self.obligations(), [])

    def payment(self, **extra):
        values = dict(
            idempotency_key=uuid.uuid4().hex, request_fingerprint='f', payer_id=uuid.uuid4(), payer_context_type='USER',
            payer_context_id=uuid.uuid4(), purpose_type='ticket', purpose_id=uuid.uuid4(), beneficiary_type=ORG,
            beneficiary_id=self.org.pk, item_amount=5, total_amount=5, currency='USD', method='MPESA', provider='fake',
            status=states.PENDING, expires_at=timezone.now() + timedelta(hours=1))
        values.update(extra)
        return Payment.objects.create(**values)

    def test_payments_open_and_refunds_open(self):
        payment = self.payment()
        self.assert_blocks('payments_open')
        Payment.objects.filter(pk=payment.pk).update(status=states.SUCCESSFUL)
        self.assertEqual(self.obligations(), [])
        refund = Refund.objects.create(
            payment=payment, amount=5, currency='USD', status=states.R_REQUESTED, reason_code='error',
            idempotency_key=uuid.uuid4().hex)
        self.assertEqual(self.obligations(), ['refunds_open'])
        Refund.objects.filter(pk=refund.pk).update(status=states.R_REFUNDED)
        self.assertEqual(self.obligations(), [])

    def test_other_organizations_obligations_do_not_block(self):
        self.payment(beneficiary_id=uuid.uuid4())
        self.assertEqual(self.obligations(), [])

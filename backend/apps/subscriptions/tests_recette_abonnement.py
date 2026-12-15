"""Recette QA-L2 : formule publique, souscription confirmée par webhook, échec, résiliation."""
from django.urls import reverse

from apps.payments.models import Payment
from apps.platform_core.testing import dispatch_outbox_now

from . import tests as base
from .models import Subscription


class SubscriptionJourneyTests(base.SubscriptionsBase):
    def test_QAL2_failure_then_success_then_cancel(self):
        plan = self.create_plan()
        query = {'owner_type': 'ORGANIZATION', 'owner_id': str(self.org.pk)}
        self.assertEqual(self.anon.get(reverse('subscriptions-plans'), query).json()['count'], 1)
        url = reverse('subscriptions-subscribe', args=[plan.pk])
        self.assertEqual(self.anon.post(url, {}, format='json').status_code, 401)

        self.assertEqual(self.subscribe(plan, last4='0002').status_code, 201)
        self.deliver_all()
        self.assertEqual(Subscription.objects.get().status, Subscription.CANCELLED)

        key = self.key()
        pending = self.subscribe(plan, last4='0004', key=key)
        self.assertEqual(pending.status_code, 201, pending.content)
        self.assertEqual((pending.json()['status'], pending.json()['has_access']), ('PENDING_PAYMENT', False))
        self.assertEqual(self.subscribe(plan).json()['code'], 'already_subscribed')
        self.assertEqual(self.subscribe(plan, last4='0004', key=key).status_code, 200)
        self.assertEqual(Payment.objects.count(), 2)

        payment = Payment.objects.get(purpose_id=pending.json()['charges'][0]['id'])
        body = self.event_body(payment)
        self.assertEqual(self.webhook(body, signed=False).status_code, 401)
        self.webhook(body)
        self.webhook(body)
        dispatch_outbox_now()
        mine = self.client_for(self.fan).get(reverse('subscriptions-mine'), {'status': 'ACTIVE'}).json()
        self.assertEqual((mine['count'], mine['results'][0]['has_access']), (1, True))
        identifier = mine['results'][0]['id']
        detail = reverse('subscriptions-mine-detail', args=[identifier])
        self.assertEqual(self.client_for(self.fan2).get(detail).status_code, 404)

        subscribers = self.client_for(self.owner).get(reverse('subscriptions-manage-subscribers', args=[plan.pk]))
        self.assertEqual(subscribers.json()['count'], 1)
        self.assertNotIn('fan.abo@example.com', subscribers.content.decode())

        cancelled = self.client_for(self.fan).post(reverse('subscriptions-cancel', args=[identifier]))
        self.assertEqual((cancelled.json()['status'], cancelled.json()['has_access']), ('CANCELLED', True))
        again = self.client_for(self.fan).post(reverse('subscriptions-cancel', args=[identifier]))
        self.assertEqual(again.status_code, 409)

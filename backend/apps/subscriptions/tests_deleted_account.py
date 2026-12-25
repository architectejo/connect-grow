"""BUG-NOTIF-COMPTE : le rappel d'un abonné au compte supprimé n'échoue plus en boucle."""
from datetime import timedelta

from django.test import TransactionTestCase
from django.utils import timezone

from apps.notifications.tests_support import DeletedRecipientMixin
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import Subscription, SubscriptionPlan

NOTICE = ('subscriptions.notify_renewal_reminder', 'Votre abonnement arrive à échéance')


class DeletedSubscriberTests(DeletedRecipientMixin, TransactionTestCase):
    def setUp(self):
        self.subscriber = self.account('abonne')
        plan = SubscriptionPlan.objects.create(
            owner_context_type='USER', owner_context_id=self.subscriber.pk, created_by_id=self.subscriber.pk,
            name='Maintenance', price=30, currency='USD')
        self.subscription = Subscription.objects.create(
            plan=plan, subscriber_id=self.subscriber.pk, price=30, currency='USD', period='MONTHLY',
            status=Subscription.ACTIVE, current_period_end=timezone.now() + timedelta(hours=5))

    def remind(self):
        self.assertEqual(services.run_due()['reminders'], 1)

    def test_reminder_of_a_deleted_account_is_dropped(self):
        self.subscriber.delete()
        self.remind()
        dispatch_outbox_now()
        self.assertDelivered(*NOTICE, [])

    def test_a_real_error_is_kept_and_retried(self):
        self.remind()
        self.assertRealErrorIsRetried(*NOTICE, [self.subscriber])

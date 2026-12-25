"""Aides de TEST : livraison d'un avis dont un destinataire n'a plus de compte."""
from unittest import mock

from django.db import transaction

from apps.identity.models import User
from apps.platform_core import services as platform_services
from apps.platform_core.models import OutboxDelivery
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import Notification


class DeletedRecipientMixin:
    """À combiner avec `TransactionTestCase` : SQLite ne vérifie la clé étrangère de `Notification.user` qu'à la
    validation de la transaction, un `TestCase` ne verrait donc pas l'échec de la livraison."""

    def account(self, name):
        return User.objects.create_user(email=f'{name}@example.com', password='x', full_name=name.title())

    def publish(self, event_type, payload, aggregate_id):
        with transaction.atomic():
            platform_services.publish_event(
                event_type, aggregate_type='test', aggregate_id=aggregate_id, payload=payload)

    def recipients(self, title):
        return list(Notification.objects.filter(title=title).order_by('created_at').values_list('user_id', flat=True))

    def assertDelivered(self, handler, title, users):
        """Livraison traitée du premier coup, et un seul avis pour chacun des comptes attendus."""
        delivery = OutboxDelivery.objects.get(handler=handler)
        self.assertEqual((delivery.status, delivery.last_error, delivery.attempts), ('done', '', 1))
        self.assertCountEqual(self.recipients(title), [user.pk for user in users])

    def assertRealErrorIsRetried(self, handler, title, users):
        """Une vraie erreur, survenue après un premier avis écrit, reste visible et n'en garde aucun ; la reprise
        prévient chacun une seule fois, et rejouer une livraison déjà traitée n'ajoute rien."""
        notify = services.notify

        def notify_then_fail(**kwargs):
            notify(**kwargs)
            raise RuntimeError

        with mock.patch.object(services, 'notify', notify_then_fail):
            dispatch_outbox_now()
        delivery = OutboxDelivery.objects.get(handler=handler)
        self.assertEqual((delivery.status, delivery.attempts), ('pending', 1))
        self.assertIn('RuntimeError', delivery.last_error)
        self.assertEqual(self.recipients(title), [])
        for _ in range(2):
            platform_services.requeue(OutboxDelivery.objects.filter(handler=handler))
            dispatch_outbox_now()
            self.assertDelivered(handler, title, users)

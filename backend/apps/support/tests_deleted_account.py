"""BUG-NOTIF-COMPTE : la réponse du support à un compte supprimé n'est plus relivrée sans fin."""
from django.test import TransactionTestCase

from apps.identity.models import User
from apps.notifications.tests_support import DeletedRecipientMixin
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import SupportTicket

HANDLER = 'support.notify_requester'
REPLY, STATUS = "Réponse du support", "Votre demande a changé de statut"


class DeletedRequesterTests(DeletedRecipientMixin, TransactionTestCase):
    def setUp(self):
        self.agent = User.objects.create_superuser(email='agent@example.com', password='x', full_name='Agent')
        self.requester = self.account('demandeur')
        self.ticket = SupportTicket.objects.create(
            reference='SUP-TEST-1', user_id=self.requester.pk, subject='Connexion impossible')

    def test_reply_to_a_deleted_account(self):
        self.requester.delete()
        message = services.staff_reply(self.agent, self.ticket.pk, "Bonjour, c'est réparé.")
        dispatch_outbox_now()
        self.assertDelivered(HANDLER, REPLY, [])
        self.assertEqual(self.ticket.messages.get(), message)  # la réponse reste dans la demande

    def test_status_change_for_a_deleted_account(self):
        self.requester.delete()
        services.staff_set_status(self.agent, self.ticket.pk, SupportTicket.RESOLVED)
        dispatch_outbox_now()
        self.assertDelivered(HANDLER, STATUS, [])

    def test_a_real_error_is_kept_and_retried(self):
        services.staff_reply(self.agent, self.ticket.pk, "Bonjour, c'est réparé.")
        self.assertRealErrorIsRetried(HANDLER, REPLY, [self.requester])

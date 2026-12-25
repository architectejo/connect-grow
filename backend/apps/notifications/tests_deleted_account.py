"""BUG-NOTIF-COMPTE : avis de `reviews` et d'`identity` dont un destinataire n'a plus de compte."""
import uuid
from datetime import timedelta

from django.test import TransactionTestCase
from django.utils import timezone

from apps.identity.models import Membership, Organization, OrganizationInvitation
from apps.platform_core.models import OutboxDelivery, OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from .models import Notification
from .tests_support import DeletedRecipientMixin

NOMINATION = ('notifications.notify_primary_admin_nomination', "Nomination d'administrateur principal")
INVITATION = 'notifications.notify_invitation_outcome'
MEMBERSHIP = 'notifications.notify_membership_change'
REVIEW = ('notifications.notify_review_reply', "Réponse à votre avis")


class DeletedRecipientTests(DeletedRecipientMixin, TransactionTestCase):
    def setUp(self):
        self.owner, gone = self.account('proprietaire'), self.account('supprime')
        self.org = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
        Membership.objects.create(organization=self.org, user=self.owner, role='OWNER')
        self.gone = str(gone.pk)
        gone.delete()
        dispatch_outbox_now()

    def reset(self):
        OutboxEvent.objects.all().delete()
        Notification.objects.all().delete()

    def deliver(self, event_type, **payload):
        self.publish(event_type, {'organization_id': str(self.org.pk), **payload}, self.org.pk)
        dispatch_outbox_now()

    def nominate(self, **payload):
        self.publish('identity.primary_admin_nomination_changed', {
            'organization_id': str(self.org.pk), 'change': 'requested', 'actor_id': None, **payload}, self.org.pk)

    def invitation(self):
        return str(OrganizationInvitation.objects.create(
            organization=self.org, role='ADMIN', token_hash='a' * 64, created_by=self.owner,
            expires_at=timezone.now() + timedelta(days=1)).pk)

    def test_nomination_whose_target_or_initiator_is_gone(self):
        for role in ('target_user_id', 'initiator_id'):
            with self.subTest(role):
                self.reset()
                self.nominate(**{role: self.gone})
                dispatch_outbox_now()
                self.assertDelivered(*NOMINATION, [self.owner])

    def test_nomination_keeps_a_real_error_and_retries_it(self):
        self.nominate(target_user_id=self.gone)
        self.assertRealErrorIsRetried(*NOMINATION, [self.owner])

    def test_nomination_with_a_malformed_identifier_stays_a_visible_failure(self):
        self.nominate(target_user_id='pas-un-uuid')
        dispatch_outbox_now()
        delivery = OutboxDelivery.objects.get(handler=NOMINATION[0])
        self.assertEqual(delivery.status, 'dead')
        self.assertIn('charge utile invalide', delivery.last_error)

    def test_confirmed_invitation_still_informs_the_confirmers(self):
        self.deliver(
            'identity.organization_invitation_changed', change='confirmed', invitation_id=self.invitation(),
            accepted_by_id=self.gone, actor_id=None, role='ADMIN')
        self.assertDelivered(INVITATION, 'Accès confirmé', [self.owner])

    def test_rejected_invitation(self):
        self.deliver('identity.organization_invitation_changed', change='rejected', accepted_by_id=self.gone)
        self.assertDelivered(INVITATION, 'Demande non confirmée', [])

    def test_membership_change(self):
        for change in ('added', 'role_changed', 'revoked', 'reactivated'):
            with self.subTest(change):
                self.reset()
                self.deliver(
                    'identity.membership_changed', user_id=self.gone, change=change, new_role='EDITOR', actor_id=None)
                self.assertDelivered(MEMBERSHIP, 'Vous avez rejoint une organisation', [])

    def test_reply_to_the_review_of_a_deleted_account(self):
        self.publish('reviews.review_replied', {
            'review_author_id': self.gone, 'offer_title': 'Table', 'seller_context_type': 'ORGANIZATION',
            'seller_context_id': str(self.org.pk)}, uuid.uuid4())
        dispatch_outbox_now()
        self.assertDelivered(*REVIEW, [])

    def test_existing_accounts_are_still_notified(self):
        self.nominate(target_user_id=str(self.owner.pk))
        self.deliver(
            'identity.membership_changed', user_id=str(self.owner.pk), change='role_changed', new_role='OWNER',
            actor_id=None)
        self.assertDelivered(*NOMINATION, [self.owner])
        self.assertDelivered(MEMBERSHIP, 'Votre rôle a changé', [self.owner])

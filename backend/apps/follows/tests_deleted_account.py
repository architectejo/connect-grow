"""BUG-NOTIF-COMPTE : un abonné au compte supprimé ne prive plus les autres de l'avis de publication."""
import uuid
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext

from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization
from apps.notifications.tests_support import DeletedRecipientMixin
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import Follow

NOTICE = ('notifications.notify_followers_of_post', 'Nouvelle publication')


class DeletedFollowerTests(DeletedRecipientMixin, TransactionTestCase):
    def setUp(self):
        self.owner, self.present = self.account('proprietaire'), self.account('present')
        self.org = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
        Membership.objects.create(organization=self.org, user=self.owner, role='OWNER')
        self.follow(self.present.pk)

    def follow(self, user_id):
        return Follow.objects.create(user_id=user_id, context_type='ORGANIZATION', context_id=self.org.pk)

    def post(self):
        services.create_post(self.owner, self.org.pk, body='Nouvelle collection disponible.')

    def test_account_deleted_before_the_delivery(self):
        gone = self.account('supprime')
        self.follow(gone.pk)
        self.post()
        gone.delete()
        dispatch_outbox_now()
        self.assertDelivered(*NOTICE, [self.present])

    def test_follow_left_without_an_account(self):
        orphan = self.follow(uuid.uuid4())
        self.post()
        dispatch_outbox_now()
        self.assertDelivered(*NOTICE, [self.present])
        orphan.refresh_from_db()
        self.assertIsNone(orphan.last_notified_at)  # personne n'a été prévenu : rien à marquer

    def test_no_follower_left(self):
        Follow.objects.all().delete()
        self.follow(uuid.uuid4())
        self.post()
        dispatch_outbox_now()
        self.assertDelivered(*NOTICE, [])

    def test_a_real_error_is_kept_and_retried(self):
        self.follow(uuid.uuid4())
        self.post()
        self.assertRealErrorIsRetried(*NOTICE, [self.present])

    def test_a_second_post_in_the_window_notifies_nobody_again(self):
        self.follow(uuid.uuid4())
        self.post()
        self.post()
        dispatch_outbox_now()
        self.assertEqual(self.recipients(NOTICE[1]), [self.present.pk])

    def test_followers_are_read_and_marked_in_batches(self):
        others = [self.account(f'abonne{i}') for i in range(4)]
        for user in others:
            self.follow(user.pk)
        self.follow(uuid.uuid4())
        self.post()
        with mock.patch.object(identity_services, 'ACCOUNT_BATCH', 3), \
                mock.patch.object(services, 'CLAIM_CHUNK', 3), CaptureQueriesContext(connection) as queries:
            dispatch_outbox_now()
        self.assertDelivered(*NOTICE, [self.present, *others])
        statements = [query['sql'] for query in queries.captured_queries]
        # 6 abonnés par lots de 3, puis 5 comptes existants marqués par lots de 3 : jamais une requête par abonné.
        self.assertEqual(len([s for s in statements if s.startswith('SELECT "identity_user"."id"')]), 2)
        self.assertEqual(len([s for s in statements if s.startswith('UPDATE "follows_follow"')]), 2)

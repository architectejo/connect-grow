"""`get_existing_account_ids` : comptes encore présents parmi des identifiants connus d'un autre module."""
import uuid
from unittest import mock

from django.test import TestCase

from . import services
from .models import User


class ExistingAccountsTests(TestCase):
    def setUp(self):
        self.ids = [
            User.objects.create_user(email=f'compte{i}@example.com', password='x', full_name='Compte').pk for i in range(4)
        ]

    def test_only_existing_accounts_once_and_in_the_given_order(self):
        User.objects.filter(pk=self.ids[0]).update(is_active=False)  # désactivé : le compte existe encore
        wanted = [self.ids[2], uuid.uuid4(), str(self.ids[0]), self.ids[2], 'pas-un-uuid', None]
        self.assertEqual(services.get_existing_account_ids(wanted), [self.ids[2], self.ids[0]])

    def test_one_query_per_batch(self):
        with mock.patch.object(services, 'ACCOUNT_BATCH', 3), self.assertNumQueries(2):
            self.assertEqual(services.get_existing_account_ids(iter(self.ids)), self.ids)
        with self.assertNumQueries(0):
            self.assertEqual(services.get_existing_account_ids([]), [])

"""ADR 0013 : `PRAGMA secure_delete` sur toutes les connexions SQLite, sans effet sous un autre moteur."""
import unittest
from unittest import mock

from django.db import connection
from django.test import SimpleTestCase, TestCase

from .sqlite_pragmas import enable_sqlite_secure_delete


class SecureDeleteTests(TestCase):
    @unittest.skipUnless(connection.vendor == 'sqlite', "réglage propre à SQLite")
    def test_the_current_connection_has_secure_delete_on(self):
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA secure_delete')
            self.assertEqual(cursor.fetchone()[0], 1)


class SecureDeleteReceiverTests(SimpleTestCase):
    def fake_connection(self, vendor):
        fake = mock.MagicMock(vendor=vendor)
        return fake, fake.cursor.return_value.__enter__.return_value

    def test_sqlite_connections_receive_the_pragma(self):
        fake, cursor = self.fake_connection('sqlite')
        enable_sqlite_secure_delete(sender=None, connection=fake)
        cursor.execute.assert_called_once_with('PRAGMA secure_delete = ON')

    def test_other_engines_are_untouched(self):
        fake, _ = self.fake_connection('mysql')
        enable_sqlite_secure_delete(sender=None, connection=fake)
        fake.cursor.assert_not_called()

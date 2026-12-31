"""SEC-DJ52-S : rehachage sans écraser un changement de mot de passe concurrent ; connexion au temps de réponse neutre."""
from unittest import mock

from django.contrib.auth.hashers import make_password
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from . import services
from .models import User

MD5 = 'django.contrib.auth.hashers.MD5PasswordHasher'
SHA = 'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher'
OLD = 'ancien-mot-de-passe'
NEW = 'nouveau-mot-de-passe'


@override_settings(PASSWORD_HASHERS=[SHA, MD5])
class RehashTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='eve@example.com', password=OLD, full_name='Eve')
        self.store(make_password(OLD, hasher='md5'))

    def store(self, encoded):
        User.objects.filter(pk=self.user.pk).update(password=encoded)

    def stored(self):
        return User.objects.get(pk=self.user.pk)

    def test_an_old_hash_is_upgraded_at_login(self):
        account = self.stored()
        self.assertTrue(account.check_password(OLD))
        self.assertTrue(self.stored().password.startswith('pbkdf2_sha1$'))
        self.assertEqual(account.password, self.stored().password)
        self.assertTrue(self.stored().check_password(OLD))

    def test_a_wrong_password_changes_nothing(self):
        before = self.stored().password
        self.assertFalse(self.stored().check_password('faux'))
        self.assertEqual(self.stored().password, before)

    def test_a_concurrent_password_change_is_never_undone(self):
        account = self.stored()  # lu avant le changement fait par une autre requête
        self.store(make_password(NEW))
        self.assertTrue(account.check_password(OLD))
        self.assertTrue(self.stored().check_password(NEW))
        self.assertFalse(self.stored().check_password(OLD))


class NeutralLoginTests(APITestCase):
    def setUp(self):
        User.objects.create_user(email='eve@example.com', password=OLD, full_name='Eve')
        User.objects.create_user(email='off@example.com', password=OLD, full_name='Off', is_active=False)

    def test_every_refusal_hashes_the_password_once_and_answers_the_same(self):
        """Compte absent, désactivé (bon ou mauvais mot de passe) ou mauvais mot de passe : même réponse, un hachage."""
        from django.contrib.auth import hashers

        encode = hashers.MD5PasswordHasher.encode
        answers = set()
        for body in (
            {'email': 'absent@example.com', 'password': OLD}, {'phone': '+243899999999', 'password': OLD},
            {'email': 'off@example.com', 'password': OLD}, {'email': 'off@example.com', 'password': 'faux'},
            {'email': 'eve@example.com', 'password': 'faux'},
        ):
            with self.subTest(body=body), mock.patch.object(
                    hashers.MD5PasswordHasher, 'encode', autospec=True, side_effect=encode) as hashing:
                response = self.client.post(reverse('token_obtain_pair'), body)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(hashing.call_count, 1)
                answers.add(response.content)
        self.assertEqual(len(answers), 1)


class ConcurrentPasswordTests(APITestCase):
    """Un changement validé pendant le contrôle de l'ancien mot de passe l'emporte toujours."""

    def setUp(self):
        self.user = User.objects.create_user(email='eve@example.com', password=OLD, full_name='Eve')

    def during_the_check(self, action):
        check = User.check_password

        def checked(account, raw):
            result = check(account, raw)
            if not self.done:
                self.done = True
                action()
            return result

        self.done = False
        return mock.patch.object(User, 'check_password', autospec=True, side_effect=checked)

    def reset(self):
        services.change_password(User.objects.get(pk=self.user.pk), NEW, source='reset')

    def login(self, password=OLD):
        return self.client.post(reverse('token_obtain_pair'), {'email': 'eve@example.com', 'password': password})

    def open_sessions(self):
        return OutstandingToken.objects.filter(user=self.user, blacklistedtoken__isnull=True).count()

    def test_no_session_opens_with_the_old_password_after_a_reset(self):
        with self.during_the_check(self.reset):
            self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.open_sessions(), 0)
        self.assertEqual(self.login(NEW).status_code, 200)

    def test_no_session_opens_on_an_account_disabled_or_deleted_meanwhile(self):
        accounts = User.objects.filter(pk=self.user.pk)
        for action in (lambda: accounts.update(is_active=False), accounts.delete):
            with self.during_the_check(action):
                self.assertEqual(self.login().status_code, 401)

    def test_a_simple_rehash_by_another_login_changes_nothing(self):
        with self.during_the_check(
                lambda: User.objects.filter(pk=self.user.pk).update(password=make_password(OLD))):
            self.assertEqual(self.login().status_code, 200)

    def test_a_change_checked_before_a_reset_never_replaces_it(self):
        self.client.force_authenticate(User.objects.get(pk=self.user.pk))
        with self.during_the_check(self.reset):
            response = self.client.post(
                reverse('change_password'), {'old_password': OLD, 'new_password': 'mot-de-passe-de-l-attaquant'})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password(NEW))

"""Textes légaux versionnés et trace de leur acceptation à l'inscription (ECA-04, CDC v1.2 §2.1, réponse client Q6)."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import IntegrityError
from django.test import TestCase, override_settings
from rest_framework.throttling import SimpleRateThrottle
from django.utils import timezone
from rest_framework.test import APIClient

from . import legal
from .models import LEGAL_TEXT_VERSIONS, LegalAcceptance, OtpCode, User
from .serializers import OTP_REJECTED
from .serializers import PRIVACY_NOT_ACCEPTED, TERMS_NOT_ACCEPTED
from .testing import LEGAL_ACCEPTANCE_PAYLOAD

REGISTER = '/api/v1/accounts/register/'
LEGAL = '/api/v1/accounts/legal/'
MY_LEGAL = '/api/v1/accounts/me/legal/'
VERSION = '2026-12-v1'


class LegalTextsApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_versions_are_public(self):
        response = self.client.get(LEGAL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'cgu': VERSION, 'confidentialite': VERSION})

    def test_each_text_is_served_raw_with_its_version(self):
        for kind, title in (('cgu', "Conditions générales d'utilisation"), ('confidentialite', 'Politique de confidentialité')):
            response = self.client.get(f'{LEGAL}{kind}/')
            self.assertEqual(response.status_code, 200, kind)
            body = response.json()
            self.assertEqual(set(body), {'kind', 'version', 'body'})
            self.assertEqual((body['kind'], body['version']), (kind, VERSION))
            self.assertTrue(body['body'].startswith(f'# {title}'), kind)

    def test_unknown_kind_is_404(self):
        for kind in ('mentions', 'CGU', '..', 'cgu.md'):
            self.assertEqual(self.client.get(f'{LEGAL}{kind}/').status_code, 404, kind)
        self.assertIsNone(legal.get_legal_text('../settings'))

    @override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'legal-throttle'}})
    def test_public_reads_are_throttled_per_ip(self):
        cache.clear()
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'legal_text': '2/hour'}):
            self.assertEqual(self.client.get(LEGAL).status_code, 200)
            self.assertEqual(self.client.get(f'{LEGAL}cgu/').status_code, 200)
            self.assertEqual(self.client.get(f'{LEGAL}confidentialite/').status_code, 429)

    def test_every_file_states_the_version_in_force(self):
        self.assertEqual(set(legal.LEGAL_TEXT_FILES), set(LEGAL_TEXT_VERSIONS))
        for kind, path in legal.LEGAL_TEXT_FILES.items():
            lines = path.read_text(encoding='utf-8').splitlines()
            self.assertIn(f'Version {LEGAL_TEXT_VERSIONS[kind]}', lines[2], kind)


class RegistrationLegalAcceptanceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def register(self, **extra):
        body = {'email': 'nouvelle@example.com', 'password': 'un-mot-de-passe-solide', 'full_name': 'Nouvelle', **extra}
        return self.client.post(REGISTER, body, format='json')

    def test_registration_without_acceptance_is_refused_and_creates_no_account(self):
        response = self.register()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {
            'accepted_terms_version': [TERMS_NOT_ACCEPTED], 'accepted_privacy_version': [PRIVACY_NOT_ACCEPTED],
        })
        self.assertEqual(TERMS_NOT_ACCEPTED, "Veuillez accepter la version en vigueur des conditions générales d'utilisation.")
        self.assertEqual(PRIVACY_NOT_ACCEPTED, "Veuillez accepter la version en vigueur de la politique de confidentialité.")
        self.assertFalse(User.objects.exists())
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_outdated_or_blank_version_is_refused(self):
        response = self.register(accepted_terms_version='2025-01-v1', accepted_privacy_version=VERSION)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'accepted_terms_version': [TERMS_NOT_ACCEPTED]})
        response = self.register(accepted_terms_version=VERSION, accepted_privacy_version='')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'accepted_privacy_version': [PRIVACY_NOT_ACCEPTED]})
        self.assertFalse(User.objects.exists())
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_null_version_is_a_clean_400(self):
        response = self.register(accepted_terms_version=None, accepted_privacy_version=VERSION)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.json()), ['accepted_terms_version'])
        self.assertFalse(User.objects.exists())

    def test_failure_while_recording_acceptances_rolls_back_the_account(self):
        # Erreur d'intégrité : réponse 400 neutre, compte annulé avec la transaction.
        with mock.patch('apps.identity.legal.record_acceptances', side_effect=IntegrityError('test')):
            response = self.register(**LEGAL_ACCEPTANCE_PAYLOAD)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'otp_code': OTP_REJECTED})
        self.assertFalse(User.objects.exists())
        # Toute autre erreur : propagée (500), sans compte créé.
        with mock.patch('apps.identity.legal.record_acceptances', side_effect=RuntimeError('test')):
            with self.assertRaises(RuntimeError):
                self.register(**LEGAL_ACCEPTANCE_PAYLOAD)
        self.assertFalse(User.objects.exists())
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_missing_acceptance_does_not_consume_the_otp(self):
        phone = '+243899000001'
        _, code = OtpCode.issue(phone, OtpCode.PURPOSE_REGISTER)
        base = {'phone': phone, 'otp_code': code, 'password': 'un-mot-de-passe-solide', 'full_name': 'Par Téléphone'}
        self.assertEqual(self.client.post(REGISTER, base, format='json').status_code, 400)
        ok = self.client.post(REGISTER, {**base, **LEGAL_ACCEPTANCE_PAYLOAD}, format='json')
        self.assertEqual(ok.status_code, 201, ok.content)

    def test_valid_registration_records_both_acceptances(self):
        before = timezone.now()
        response = self.register(**LEGAL_ACCEPTANCE_PAYLOAD)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertNotIn('accepted_terms_version', response.json())
        self.assertNotIn('accepted_privacy_version', response.json())
        user = User.objects.get(email='nouvelle@example.com')
        rows = {a.document: a for a in user.legal_acceptances.all()}
        self.assertEqual(set(rows), {'cgu', 'confidentialite'})
        for row in rows.values():
            self.assertEqual((row.version, row.source), (VERSION, 'register'))
            self.assertTrue(before <= row.accepted_at <= timezone.now())

    def test_patch_me_ignores_the_acceptance_fields(self):
        user = User.objects.create_user(email='moi@example.com', password='x', full_name='Moi')
        self.client.force_authenticate(user)
        response = self.client.patch('/api/v1/accounts/me/', {
            'full_name': 'Moi Renommé', 'accepted_terms_version': 'autre', 'accepted_privacy_version': VERSION,
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['full_name'], 'Moi Renommé')
        self.assertFalse(LegalAcceptance.objects.exists())


class MyLegalAcceptancesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(email='moi@example.com', password='x', full_name='Moi')

    def test_anonymous_is_refused(self):
        self.assertEqual(self.client.get(MY_LEGAL).status_code, 401)

    def test_account_without_acceptance_is_not_up_to_date(self):
        self.client.force_authenticate(self.user)
        response = self.client.get(MY_LEGAL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            'acceptances': [], 'current': {'cgu': VERSION, 'confidentialite': VERSION}, 'up_to_date': False,
        })

    def test_registered_account_is_up_to_date_and_only_the_latest_acceptance_is_listed(self):
        old = timezone.now() - timedelta(days=30)
        LegalAcceptance.objects.create(user=self.user, document='cgu', version='2026-01-v1', accepted_at=old)
        legal.record_acceptances(self.user, legal.current_versions())
        self.client.force_authenticate(self.user)
        body = self.client.get(MY_LEGAL).json()
        self.assertTrue(body['up_to_date'])
        self.assertEqual([(a['document'], a['version']) for a in body['acceptances']],
                         [('cgu', VERSION), ('confidentialite', VERSION)])
        self.assertTrue(all(a['accepted_at'] for a in body['acceptances']))

    def test_outdated_acceptance_is_not_up_to_date(self):
        LegalAcceptance.objects.create(user=self.user, document='cgu', version=VERSION)
        LegalAcceptance.objects.create(user=self.user, document='confidentialite', version='2026-01-v1')
        self.client.force_authenticate(self.user)
        body = self.client.get(MY_LEGAL).json()
        self.assertFalse(body['up_to_date'])
        self.assertEqual(len(body['acceptances']), 2)

    def test_acceptances_of_another_account_are_not_listed(self):
        other = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')
        legal.record_acceptances(other, legal.current_versions())
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get(MY_LEGAL).json()['acceptances'], [])


class AdminDeletesAccountWithAcceptancesTests(TestCase):
    """Les acceptations, en lecture seule dans leur admin, n'empêchent pas la suppression d'un compte (CASCADE)."""

    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser(email='admin@example.com', password='x', full_name='Admin')
        self.client.force_login(self.admin)

    def register(self, email):
        body = {'email': email, 'password': 'un-mot-de-passe-solide', 'full_name': 'Inscrit', **LEGAL_ACCEPTANCE_PAYLOAD}
        response = APIClient().post(REGISTER, body, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return User.objects.get(email=email)

    def test_direct_deletion_of_an_acceptance_stays_refused(self):
        user = self.register('inscrit@example.com')
        acceptance = user.legal_acceptances.first()
        response = self.client.post(f'/admin/identity/legalacceptance/{acceptance.pk}/delete/', {'post': 'yes'})
        self.assertEqual(response.status_code, 403)
        self.assertTrue(LegalAcceptance.objects.filter(pk=acceptance.pk).exists())

    def test_superuser_deletes_a_registered_account_and_its_acceptances(self):
        user = self.register('inscrit@example.com')
        response = self.client.post(f'/admin/identity/user/{user.pk}/delete/', {'post': 'yes'})
        self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
        self.assertFalse(LegalAcceptance.objects.filter(user_id=user.pk).exists())

    def test_bulk_action_deletes_registered_accounts_and_their_acceptances(self):
        ids = [str(self.register(f'inscrit{i}@example.com').pk) for i in range(2)]
        response = self.client.post('/admin/identity/user/', {
            'action': 'delete_selected', '_selected_action': ids, 'post': 'yes',
        })
        self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertFalse(User.objects.filter(pk__in=ids).exists())
        self.assertFalse(LegalAcceptance.objects.exists())

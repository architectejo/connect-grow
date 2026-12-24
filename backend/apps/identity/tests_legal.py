"""Textes légaux versionnés, trace de leur acceptation à l'inscription (ECA-04, CDC v1.2 §2.1, réponse client Q6),
réacceptation et consultation des anciennes versions (ECA-04b)."""
import re
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.db import IntegrityError, connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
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
# Versions en vigueur, par document : elles évoluent séparément.
TERMS, PRIVACY = LEGAL_TEXT_VERSIONS['cgu'], LEGAL_TEXT_VERSIONS['confidentialite']


class LegalTextsApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_versions_are_public(self):
        response = self.client.get(LEGAL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'cgu': TERMS, 'confidentialite': PRIVACY})

    def test_each_text_is_served_raw_with_its_version(self):
        for kind, title in (('cgu', "Conditions générales d'utilisation"), ('confidentialite', 'Politique de confidentialité')):
            response = self.client.get(f'{LEGAL}{kind}/')
            self.assertEqual(response.status_code, 200, kind)
            body = response.json()
            self.assertEqual(set(body), {'kind', 'version', 'body', 'is_current'})
            self.assertEqual((body['kind'], body['version'], body['is_current']), (kind, LEGAL_TEXT_VERSIONS[kind], True))
            self.assertTrue(body['body'].startswith(f'# {title}'), kind)

    def test_unknown_kind_is_404(self):
        for kind in ('mentions', 'CGU', '..', 'cgu.md'):
            self.assertEqual(self.client.get(f'{LEGAL}{kind}/').status_code, 404, kind)
            self.assertEqual(self.client.get(f'{LEGAL}{kind}/versions/').status_code, 404, kind)
        self.assertIsNone(legal.get_legal_text('../settings'))
        self.assertIsNone(legal.get_legal_versions('../settings'))

    @override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'legal-throttle'}})
    def test_public_reads_are_throttled_per_ip(self):
        cache.clear()
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'legal_text': '2/hour'}):
            self.assertEqual(self.client.get(LEGAL).status_code, 200)
            self.assertEqual(self.client.get(f'{LEGAL}cgu/').status_code, 200)
            self.assertEqual(self.client.get(f'{LEGAL}confidentialite/').status_code, 429)
            self.assertEqual(self.client.get(f'{LEGAL}cgu/versions/').status_code, 429)

    def test_every_file_states_the_version_in_force(self):
        self.assertEqual(set(legal.LEGAL_TEXT_FILES), set(LEGAL_TEXT_VERSIONS))
        for kind, path in legal.LEGAL_TEXT_FILES.items():
            lines = path.read_text(encoding='utf-8').splitlines()
            self.assertIn(f'Version {LEGAL_TEXT_VERSIONS[kind]}', lines[2], kind)


class LegalArchiveRegistryTests(SimpleTestCase):
    """Cohérence entre les registres du code et les fichiers de `legal_texts/`."""

    @staticmethod
    def sort_key(version):
        match = re.fullmatch(r'(\d{4})-(\d{2})-v(\d+)', version)
        assert match, f"Version mal formée : {version}"
        return tuple(int(part) for part in match.groups())

    def test_registry_and_files_match(self):
        self.assertEqual(set(legal.LEGAL_TEXT_ARCHIVES), set(legal.LEGAL_TEXT_FILES))
        max_length = LegalAcceptance._meta.get_field('version').max_length
        registered, published = [], set()
        for kind, archives in legal.LEGAL_TEXT_ARCHIVES.items():
            versions = [LEGAL_TEXT_VERSIONS[kind], *(version for version, _ in archives)]
            # Du plus récent au plus ancien, sans doublon ; la version en vigueur n'est pas aussi archivée.
            keys = [self.sort_key(version) for version in versions]
            self.assertEqual(keys, sorted(set(keys), reverse=True), kind)
            self.assertTrue(all(len(version) <= max_length for version in versions), kind)
            for version, path in archives:
                self.assertEqual(path.parent, legal.LEGAL_ARCHIVE_DIR, path.name)
                self.assertIn(f'Version {version}', path.read_text(encoding='utf-8').splitlines()[2], path.name)
                registered.append(path.name)
            # Un texte publié ne change pas : des comptes ont accepté exactement celui-ci.
            for version, path in [(LEGAL_TEXT_VERSIONS[kind], legal.LEGAL_TEXT_FILES[kind]), *archives]:
                published.add((kind, version))
                self.assertEqual(
                    legal.LEGAL_TEXT_FINGERPRINTS.get((kind, version)), legal.text_fingerprint(path),
                    f"{path.name} : le texte publié sous la version {version} a changé, ou son empreinte manque. "
                    "Publiez une nouvelle version (marche à suivre en tête de legal.py).",
                )
        self.assertEqual(set(legal.LEGAL_TEXT_FINGERPRINTS), published)
        # Aucun fichier oublié dans le dossier, aucun fichier partagé par deux versions.
        on_disk = sorted(path.name for path in legal.LEGAL_ARCHIVE_DIR.iterdir() if path.name != '.gitkeep')
        self.assertEqual(sorted(registered), on_disk)

    def test_fingerprint_ignores_line_endings_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'texte.md'
            fingerprints = []
            for content in (b'# Titre\n\nUn mot.\n', b'# Titre\r\n\r\nUn mot.\r\n', b'# Titre\n\nUn mot !\n'):
                path.write_bytes(content)
                fingerprints.append(legal.text_fingerprint(path))
        self.assertEqual(fingerprints[0], fingerprints[1])
        self.assertNotEqual(fingerprints[0], fingerprints[2])


class LegalOldVersionsApiTests(TestCase):
    """Anciennes versions simulées par patch : aucune n'existe encore en production."""

    OLDER, OLDEST = '2026-03-v2', '2026-01-v1'

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        archives = []
        for version in (self.OLDER, self.OLDEST):
            path = Path(folder.name) / f'cgu-{version}.md'
            path.write_text(f'# Anciennes CGU\n\nVersion {version}\n', encoding='utf-8')
            archives.append((version, path))
        patcher = mock.patch.dict(legal.LEGAL_TEXT_ARCHIVES, {'cgu': tuple(archives), 'confidentialite': ()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_versions_are_listed_from_newest_to_oldest(self):
        response = self.client.get(f'{LEGAL}cgu/versions/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            'kind': 'cgu', 'current': TERMS, 'versions': [TERMS, self.OLDER, self.OLDEST],
        })

    def test_document_without_archive_lists_only_the_version_in_force(self):
        self.assertEqual(self.client.get(f'{LEGAL}confidentialite/versions/').json(), {
            'kind': 'confidentialite', 'current': PRIVACY, 'versions': [PRIVACY],
        })

    def test_an_old_version_is_served_and_marked_as_not_current(self):
        for version in (self.OLDER, self.OLDEST):
            response = self.client.get(f'{LEGAL}cgu/', {'version': version})
            self.assertEqual(response.status_code, 200, version)
            self.assertEqual(response.json(), {
                'kind': 'cgu', 'version': version, 'body': f'# Anciennes CGU\n\nVersion {version}\n', 'is_current': False,
            })

    def test_the_version_in_force_is_the_default(self):
        default = self.client.get(f'{LEGAL}cgu/').json()
        self.assertEqual((default['version'], default['is_current']), (TERMS, True))
        self.assertEqual(self.client.get(f'{LEGAL}cgu/', {'version': TERMS}).json(), default)

    def test_unknown_version_is_404(self):
        for version in ('', '2025-01-v1', '2026-01-V1', f'cgu-{self.OLDEST}.md', '../cgu.md', 'archive/.gitkeep'):
            self.assertEqual(self.client.get(f'{LEGAL}cgu/', {'version': version}).status_code, 404, version)
        # Une ancienne version des CGU n'est pas une version de la politique de confidentialité.
        self.assertEqual(self.client.get(f'{LEGAL}confidentialite/', {'version': self.OLDEST}).status_code, 404)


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
        response = self.register(accepted_terms_version='2025-01-v1', accepted_privacy_version=PRIVACY)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'accepted_terms_version': [TERMS_NOT_ACCEPTED]})
        response = self.register(accepted_terms_version=TERMS, accepted_privacy_version='')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'accepted_privacy_version': [PRIVACY_NOT_ACCEPTED]})
        self.assertFalse(User.objects.exists())
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_null_version_is_a_clean_400(self):
        response = self.register(accepted_terms_version=None, accepted_privacy_version=PRIVACY)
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
        for document, row in rows.items():
            self.assertEqual((row.version, row.source), (LEGAL_TEXT_VERSIONS[document], 'register'))
            self.assertTrue(before <= row.accepted_at <= timezone.now())

    def test_patch_me_ignores_the_acceptance_fields(self):
        user = User.objects.create_user(email='moi@example.com', password='x', full_name='Moi')
        self.client.force_authenticate(user)
        response = self.client.patch('/api/v1/accounts/me/', {
            'full_name': 'Moi Renommé', 'accepted_terms_version': 'autre', 'accepted_privacy_version': PRIVACY,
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
            'acceptances': [], 'current': {'cgu': TERMS, 'confidentialite': PRIVACY}, 'up_to_date': False,
        })

    def test_registered_account_is_up_to_date_and_only_the_latest_acceptance_is_listed(self):
        old = timezone.now() - timedelta(days=30)
        LegalAcceptance.objects.create(user=self.user, document='cgu', version='2026-01-v1', accepted_at=old)
        legal.record_acceptances(self.user, legal.current_versions())
        self.client.force_authenticate(self.user)
        body = self.client.get(MY_LEGAL).json()
        self.assertTrue(body['up_to_date'])
        self.assertEqual([(a['document'], a['version']) for a in body['acceptances']],
                         [('cgu', TERMS), ('confidentialite', PRIVACY)])
        self.assertTrue(all(a['accepted_at'] for a in body['acceptances']))

    def test_outdated_acceptance_is_not_up_to_date(self):
        LegalAcceptance.objects.create(user=self.user, document='cgu', version=TERMS)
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


class ReacceptanceTests(TestCase):
    """`POST me/legal/` : acceptation des versions en vigueur par un compte existant (ECA-04b)."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(email='moi@example.com', password='x', full_name='Moi')
        self.client.force_authenticate(self.user)
        self.old_date = timezone.now() - timedelta(days=200)

    def accept_old(self, document, version='2026-01-v1'):
        return LegalAcceptance.objects.create(
            user=self.user, document=document, version=version, accepted_at=self.old_date,
        )

    def post(self, **body):
        return self.client.post(MY_LEGAL, body, format='json')

    def test_anonymous_is_refused(self):
        response = APIClient().post(MY_LEGAL, LEGAL_ACCEPTANCE_PAYLOAD, format='json')
        self.assertEqual(response.status_code, 401)
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_existing_account_accepts_the_versions_in_force(self):
        self.accept_old('cgu')
        self.accept_old('confidentialite')
        self.assertFalse(self.client.get(MY_LEGAL).json()['up_to_date'])
        before = timezone.now()
        response = self.post(**LEGAL_ACCEPTANCE_PAYLOAD)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), self.client.get(MY_LEGAL).json())
        self.assertTrue(response.json()['up_to_date'])
        self.assertEqual([(a['document'], a['version']) for a in response.json()['acceptances']],
                         [('cgu', TERMS), ('confidentialite', PRIVACY)])
        self.assertEqual(self.user.legal_acceptances.filter(version='2026-01-v1').count(), 2)  # historique conservé
        rows = self.user.legal_acceptances.filter(source='reaccept')
        self.assertEqual({(row.document, row.version) for row in rows}, {('cgu', TERMS), ('confidentialite', PRIVACY)})
        self.assertTrue(all(before <= row.accepted_at <= timezone.now() for row in rows))

    def test_repeated_submission_adds_nothing(self):
        first = self.post(**LEGAL_ACCEPTANCE_PAYLOAD)
        second = self.post(**LEGAL_ACCEPTANCE_PAYLOAD)
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(LegalAcceptance.objects.count(), 2)

    def test_only_the_missing_document_is_recorded(self):
        kept = self.accept_old('cgu', TERMS)
        self.assertEqual(self.post(**LEGAL_ACCEPTANCE_PAYLOAD).status_code, 200)
        self.assertEqual(self.user.legal_acceptances.get(document='cgu').pk, kept.pk)
        self.assertEqual(self.user.legal_acceptances.get(document='confidentialite').source, 'reaccept')

    def test_simultaneous_submissions_are_serialized_on_the_account(self):
        """Le compte est verrouillé par une écriture AVANT la lecture des acceptations : le second envoi attend."""
        updated_at = User.objects.get(pk=self.user.pk).updated_at
        with CaptureQueriesContext(connection) as queries:
            legal.reaccept(self.user, legal.current_versions())
        statements = [query['sql'] for query in queries if 'SAVEPOINT' not in query['sql']]
        user_table = connection.ops.quote_name(User._meta.db_table)
        self.assertTrue(statements[0].startswith(f'UPDATE {user_table}'), statements[0])
        self.assertTrue(statements[1].startswith('SELECT') and 'identity_legalacceptance' in statements[1], statements[1])
        self.assertEqual(User.objects.get(pk=self.user.pk).updated_at, updated_at)

    def test_account_deleted_meanwhile_is_a_clean_401(self):
        """Compte supprimé entre l'authentification et le verrou : 401, comme pour tout jeton d'un compte disparu."""
        User.objects.filter(pk=self.user.pk).delete()
        response = self.post(**LEGAL_ACCEPTANCE_PAYLOAD)
        self.assertEqual(response.status_code, 401, response.content)
        self.assertEqual(response.json(), {'detail': "Ce compte n'existe plus.", 'code': 'user_not_found'})
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_missing_or_outdated_version_is_refused_without_any_write(self):
        terms, privacy = {'accepted_terms_version': TERMS}, {'accepted_privacy_version': PRIVACY}
        cases = (
            ({}, {'accepted_terms_version': [TERMS_NOT_ACCEPTED], 'accepted_privacy_version': [PRIVACY_NOT_ACCEPTED]}),
            (terms, {'accepted_privacy_version': [PRIVACY_NOT_ACCEPTED]}),
            (privacy, {'accepted_terms_version': [TERMS_NOT_ACCEPTED]}),
            ({**terms, 'accepted_privacy_version': ''}, {'accepted_privacy_version': [PRIVACY_NOT_ACCEPTED]}),
            ({**privacy, 'accepted_terms_version': '2026-01-v1'}, {'accepted_terms_version': [TERMS_NOT_ACCEPTED]}),
        )
        for body, errors in cases:
            response = self.post(**body)
            self.assertEqual((response.status_code, response.json()), (400, errors), body)
            # Même corps d'erreur qu'à l'inscription.
            register = APIClient().post(REGISTER, {
                'email': 'autre@example.com', 'password': 'un-mot-de-passe-solide', 'full_name': 'Autre', **body,
            }, format='json')
            self.assertEqual((register.status_code, register.json()), (400, errors), body)
        for body in ({**terms, 'accepted_privacy_version': None}, {**terms, 'accepted_privacy_version': ['x']}):
            response = self.post(**body)
            self.assertEqual((response.status_code, list(response.json())), (400, ['accepted_privacy_version']))
        self.assertEqual(self.client.post(MY_LEGAL, [LEGAL_ACCEPTANCE_PAYLOAD], format='json').status_code, 400)
        self.assertFalse(LegalAcceptance.objects.exists())

    def test_new_version_published_after_registration(self):
        self.accept_old('cgu', TERMS)
        self.accept_old('confidentialite', PRIVACY)
        self.assertTrue(self.client.get(MY_LEGAL).json()['up_to_date'])
        with mock.patch.dict(LEGAL_TEXT_VERSIONS, {'cgu': '2027-06-v2'}):
            self.assertFalse(self.client.get(MY_LEGAL).json()['up_to_date'])
            self.assertEqual(self.post(**LEGAL_ACCEPTANCE_PAYLOAD).json(), {'accepted_terms_version': [TERMS_NOT_ACCEPTED]})
            response = self.post(accepted_terms_version='2027-06-v2', accepted_privacy_version=PRIVACY)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertTrue(response.json()['up_to_date'])
            self.assertEqual(self.user.legal_acceptances.count(), 3)
        # Retour à une version déjà acceptée : jamais redemandée, donc jamais bloquée « non à jour », même si la dernière
        # acceptation porte une autre version que celle en vigueur.
        body = self.post(**LEGAL_ACCEPTANCE_PAYLOAD).json()
        self.assertTrue(body['up_to_date'])
        self.assertEqual((body['acceptances'][0]['version'], body['current']['cgu']), ('2027-06-v2', TERMS))
        self.assertEqual(self.user.legal_acceptances.count(), 3)

    def test_only_the_connected_account_is_concerned(self):
        other = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')
        self.assertEqual(self.post(**LEGAL_ACCEPTANCE_PAYLOAD, user=str(other.pk)).status_code, 200)
        self.assertFalse(other.legal_acceptances.exists())
        self.assertEqual(self.user.legal_acceptances.count(), 2)

    def test_neither_ip_nor_user_agent_is_stored(self):
        self.assertEqual({field.name for field in LegalAcceptance._meta.get_fields()}, {
            'id', 'created_at', 'updated_at', 'user', 'document', 'version', 'accepted_at', 'source',
        })

    @override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'reaccept-throttle'}})
    def test_writes_are_throttled_per_account_and_reads_are_not(self):
        cache.clear()
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'profile_write': '2/hour'}):
            for expected in (200, 200, 429):
                self.assertEqual(self.post(**LEGAL_ACCEPTANCE_PAYLOAD).status_code, expected)
            self.assertEqual(self.client.get(MY_LEGAL).status_code, 200)
            other = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')
            self.client.force_authenticate(other)
            self.assertEqual(self.post(**LEGAL_ACCEPTANCE_PAYLOAD).status_code, 200)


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

"""ECA-02 : chiffrement au repos des soumissions (ADR 0013)."""
import base64
import hashlib
import io
import os
import shutil
import tempfile
import uuid
from datetime import timedelta
from unittest import mock
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, migrations
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.views.debug import SafeExceptionReporterFilter
from rest_framework.response import Response

from apps.common.exception_handler import CodedAPIException
from apps.common.private_files import PrivateDocumentStorage
from apps.common.testing_clock import OrderedClockMixin
from apps.moderation.models import AuditLog

from . import checks, crypto, files, key_migration, services, views
from .models import Tender, TenderSubmission
from .tests import AMOUNT, NOTE, PDF, Base, pdf


def make_key():
    return base64.b64encode(os.urandom(32)).decode()


KEY_V1, KEY_V2 = make_key(), make_key()
ID_A, ID_B, TENDER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
BIDDER, OTHER_BIDDER = f'ORGANIZATION:{uuid.uuid4()}', f'PROVIDER:{uuid.uuid4()}'
ONLY_V1 = dict(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1')
V2_ACTIVE = dict(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2},v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v2')
ONLY_V2 = dict(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v2')


def failing_delete_for(names):
    """`PrivateDocumentStorage.delete` qui échoue pour `names` (fichier verrouillé, droits) et supprime les autres."""
    original = PrivateDocumentStorage.delete

    def delete(storage, name):
        if name in names:
            raise PermissionError("Suppression refusée (simulation).")
        return original(storage, name)

    return mock.patch.object(PrivateDocumentStorage, 'delete', delete)


def failing_on_call(target, attribute, call_number):
    """Remplace `target.attribute` par une version qui lève `OSError` à l'appel n° `call_number`."""
    real = getattr(target, attribute)
    calls = []

    def wrapper(*args, **kwargs):
        calls.append(1)
        if len(calls) == call_number:
            raise OSError("Disque plein (simulation).")
        return real(*args, **kwargs)

    return mock.patch.object(target, attribute, side_effect=wrapper)


class CryptoUnitTests(SimpleTestCase):
    def test_round_trip_of_payload_and_file(self):
        dek = crypto.new_dek()
        blob = crypto.seal_payload(dek, ID_A, TENDER, BIDDER, amount=Decimal('98765.43'), currency='CDF', note='Café à 2000 \u20ac')
        self.assertEqual(
            crypto.open_payload(dek, ID_A, TENDER, BIDDER, blob),
            {'amount': Decimal('98765.43'), 'currency': 'CDF', 'note': 'Café à 2000 \u20ac'},
        )
        sealed = crypto.seal_file(dek, ID_A, TENDER, BIDDER, PDF)
        self.assertNotIn(b'%PDF', sealed)
        self.assertEqual(crypto.open_file(dek, ID_A, TENDER, BIDDER, sealed), PDF)

    def test_two_sealings_of_the_same_content_differ(self):
        dek = crypto.new_dek()
        self.assertNotEqual(crypto.seal_file(dek, ID_A, TENDER, BIDDER, PDF), crypto.seal_file(dek, ID_A, TENDER, BIDDER, PDF))

    def test_blob_is_bound_to_submission_tender_and_field(self):
        dek = crypto.new_dek()
        blob = crypto.seal_payload(dek, ID_A, TENDER, BIDDER, amount=Decimal('1'), currency='USD', note='')
        sealed = crypto.seal_file(dek, ID_A, TENDER, BIDDER, PDF)
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_payload(dek, ID_B, TENDER, BIDDER, blob)
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_payload(dek, ID_A, uuid.uuid4(), BIDDER, blob)
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_file(dek, ID_B, TENDER, BIDDER, sealed)
        with self.assertRaises(crypto.DecryptionError):  # autre contexte soumissionnaire
            crypto.open_payload(dek, ID_A, TENDER, OTHER_BIDDER, blob)
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_file(dek, ID_A, TENDER, OTHER_BIDDER, sealed)
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_file(dek, ID_A, TENDER, BIDDER, base64.urlsafe_b64decode(blob))  # champ différent

    def test_tampered_blob_and_wrong_dek_fail(self):
        dek = crypto.new_dek()
        sealed = bytearray(crypto.seal_file(dek, ID_A, TENDER, BIDDER, PDF))
        sealed[20] ^= 1
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_file(dek, ID_A, TENDER, BIDDER, bytes(sealed))
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_file(crypto.new_dek(), ID_A, TENDER, BIDDER, crypto.seal_file(dek, ID_A, TENDER, BIDDER, PDF))
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_file(dek, ID_A, TENDER, BIDDER, b'court')

    def test_wrong_master_key_and_wrapped_dek_bound_to_submission(self):
        dek = crypto.new_dek()
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'):
            wrapped, version = crypto.wrap_dek(dek, ID_A)
            self.assertEqual((crypto.unwrap_dek(wrapped, version, ID_A), version), (dek, 'v1'))
            with self.assertRaises(crypto.DecryptionError):
                crypto.unwrap_dek(wrapped, version, ID_B)
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v1'):
            with self.assertRaises(crypto.DecryptionError):
                crypto.unwrap_dek(wrapped, 'v1', ID_A)
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v2'):
            with self.assertRaises(crypto.DecryptionError):
                crypto.unwrap_dek(wrapped, 'v1', ID_A)  # version retirée

    def test_rotation_rewraps_the_same_dek(self):
        dek = crypto.new_dek()
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'):
            wrapped, _ = crypto.wrap_dek(dek, ID_A)
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2},v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v2'):
            new_wrapped, version = crypto.rewrap(wrapped, 'v1', ID_A)
            self.assertEqual(version, 'v2')
            self.assertEqual(crypto.unwrap_dek(new_wrapped, 'v2', ID_A), dek)
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v2'):
            self.assertEqual(crypto.unwrap_dek(new_wrapped, 'v2', ID_A), dek)

    def test_identifiers_are_normalized_in_the_aad(self):
        dek, bidder_id = crypto.new_dek(), uuid.uuid4()
        label = crypto.bidder_label('ORGANIZATION', bidder_id)
        self.assertEqual(label, crypto.bidder_label('ORGANIZATION', str(bidder_id).upper()))
        self.assertEqual(label, crypto.bidder_label('ORGANIZATION', bidder_id.hex))
        blob = crypto.seal_payload(dek, ID_A, TENDER, label, amount=Decimal('5'), currency='USD', note='')
        self.assertEqual(crypto.open_payload(dek, str(ID_A).upper(), TENDER.hex, label, blob)['amount'], Decimal('5'))
        with override_settings(**ONLY_V1):
            wrapped, version = crypto.wrap_dek(dek, ID_A)
            self.assertEqual(crypto.unwrap_dek(wrapped, version, str(ID_A).upper()), dek)

    def test_parse_keys_rejects_bad_entries(self):
        for raw in ('v1', 'v1:pas-du-base64!', f'v1:{base64.b64encode(b"court").decode()}',
                    f'v1:{KEY_V1},v1:{KEY_V2}', f'mauvaise version:{KEY_V1}'):
            with self.assertRaises(crypto.EncryptionConfigError, msg=raw):
                crypto.parse_keys(raw)
        self.assertEqual(list(crypto.parse_keys(f'v2:{KEY_V2}, v1:{KEY_V1}')), ['v2', 'v1'])

    def test_dev_and_test_derive_a_key_from_secret_key_but_production_does_not(self):
        with override_settings(TENDER_ENCRYPTION_KEYS='', DJANGO_ENV='test'):
            keys, active = crypto.keyring()
            self.assertEqual((active, len(keys[active])), ('dev', 32))
        with override_settings(TENDER_ENCRYPTION_KEYS='', DJANGO_ENV='production'):
            with self.assertRaises(crypto.EncryptionConfigError):
                crypto.keyring()
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v9'):
            with self.assertRaises(crypto.EncryptionConfigError):
                crypto.keyring()


class StartupCheckTests(SimpleTestCase):
    def run_check(self, **overrides):
        with override_settings(DJANGO_ENV='production', **overrides):
            return checks.check_tender_encryption_keys(None)

    def test_silent_in_dev_and_test(self):
        with override_settings(DJANGO_ENV='test', TENDER_ENCRYPTION_KEYS=''):
            self.assertEqual(checks.check_tender_encryption_keys(None), [])
        with override_settings(DJANGO_ENV='dev', TENDER_ENCRYPTION_KEYS='bidon'):
            self.assertEqual(checks.check_tender_encryption_keys(None), [])

    def test_valid_configuration_passes(self):
        self.assertEqual(self.run_check(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'), [])

    def test_missing_malformed_unknown_active_or_secret_key_are_errors(self):
        cases = [
            dict(TENDER_ENCRYPTION_KEYS=''),
            dict(TENDER_ENCRYPTION_KEYS='v1:abc'),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v2'),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{base64.b64encode(b"x" * 32).decode()}', SECRET_KEY='x' * 32),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', SECRET_KEY=KEY_V1),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{base64.b64encode(bytes(32)).decode()}', TENDER_ENCRYPTION_ACTIVE='v1'),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{base64.b64encode(b"A" * 32).decode()}', TENDER_ENCRYPTION_ACTIVE='v1'),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1', SOCIAL_TOKEN_KEY=KEY_V1),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1', EVENTS_TICKET_SECRET=KEY_V1),
            dict(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE=''),  # version active implicite
        ]
        for overrides in cases:
            errors = self.run_check(**overrides)
            self.assertEqual([e.id for e in errors], ['tenders.E001'], overrides)
            for error in errors:  # aucun secret dans le message
                self.assertNotIn(KEY_V1, f'{error.msg}{error.hint}')


    def single_error(self, **overrides):
        errors = self.run_check(**overrides)
        self.assertEqual([e.id for e in errors], ['tenders.E001'], overrides)
        return f'{errors[0].msg}{errors[0].hint}'

    def test_passphrase_is_refused(self):
        passphrase = b'Kinshasa-Connecte+Offres2026!xyz'
        self.assertEqual(len(passphrase), 32)
        self.assertGreaterEqual(len(set(passphrase)), checks.MIN_DISTINCT_BYTES)  # refusée pour une autre raison
        encoded = base64.b64encode(passphrase).decode()
        message = self.single_error(TENDER_ENCRYPTION_KEYS=f'v1:{encoded}', TENDER_ENCRYPTION_ACTIVE='v1')
        self.assertIn('imprimables', message)
        self.assertNotIn(encoded, message)

    def test_reused_random_secret_key_is_refused_in_both_base64_alphabets_and_hashed(self):
        while True:
            raw = os.urandom(32)
            urlsafe = base64.urlsafe_b64encode(raw).decode()
            if '-' in urlsafe or '_' in urlsafe:
                break
        key = base64.b64encode(raw).decode()
        # SECRET_KEY générée comme token_urlsafe (sans remplissage), puis en base64 standard.
        for secret in (urlsafe.rstrip('='), key):
            message = self.single_error(TENDER_ENCRYPTION_KEYS=f'v1:{key}', TENDER_ENCRYPTION_ACTIVE='v1', SECRET_KEY=secret)
            self.assertIn('reprend SECRET_KEY', message)
            self.assertNotIn(key, message)
        hashed = base64.b64encode(hashlib.sha256(b'cle-django-de-production').digest()).decode()
        message = self.single_error(
            TENDER_ENCRYPTION_KEYS=f'v1:{hashed}', TENDER_ENCRYPTION_ACTIVE='v1', SECRET_KEY='cle-django-de-production',
        )
        self.assertIn('reprend SECRET_KEY', message)
        message = self.single_error(TENDER_ENCRYPTION_KEYS=f'v1:{key}', TENDER_ENCRYPTION_ACTIVE='v1', SOCIAL_TOKEN_KEY=urlsafe)
        self.assertIn('reprend SOCIAL_TOKEN_KEY', message)

    def test_two_versions_with_the_same_bytes_are_refused(self):
        message = self.single_error(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V1},v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v2')
        self.assertIn('même clé', message)

    def test_distinct_bytes_threshold_is_twenty(self):
        below = base64.b64encode(bytes(128 + i % 19 for i in range(32))).decode()
        at = base64.b64encode(bytes(128 + i % 20 for i in range(32))).decode()
        self.assertIn('entropie', self.single_error(TENDER_ENCRYPTION_KEYS=f'v1:{below}', TENDER_ENCRYPTION_ACTIVE='v1'))
        self.assertEqual(self.run_check(TENDER_ENCRYPTION_KEYS=f'v1:{at}', TENDER_ENCRYPTION_ACTIVE='v1'), [])


class DurableFileTests(SimpleTestCase):
    def setUp(self):
        root = tempfile.mkdtemp(prefix='tenders-files-')
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.root = root
        self.storage = FileSystemStorage(location=root)

    def test_the_name_returned_by_the_storage_is_used_and_the_file_is_synced(self):
        self.storage.save('bids/a.enc', ContentFile(b'existant'))
        with mock.patch('apps.tenders.files.os.fsync', wraps=os.fsync) as fsync:
            saved = files.save_durably(self.storage, 'bids/a.enc', b'nouveau')
        self.assertNotEqual(saved, 'bids/a.enc')  # collision : le stockage a choisi un autre nom
        with self.storage.open(saved, 'rb') as handle:
            self.assertEqual(handle.read(), b'nouveau')
        self.assertTrue(fsync.called)

    def test_a_mismatching_read_back_removes_the_written_file(self):
        class TruncatingStorage(FileSystemStorage):
            def open(self, name, mode='rb'):
                return ContentFile(b'tronque', name=name)

        storage = TruncatingStorage(location=self.root)
        with self.assertRaises(files.FileWriteCheckError):
            files.save_durably(storage, 'bids/b.enc', b'contenu complet')
        self.assertEqual(storage.listdir('bids')[1], [])


class EncryptedSubmissionTests(OrderedClockMixin, Base):
    def stored_bytes(self, submission):
        with submission.document.storage.open(submission.document.name, 'rb') as handle:
            return handle.read()

    def test_nothing_sensitive_is_readable_in_database_or_file(self):
        response = self.submit()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual((response.json()['amount'], response.json()['note']), (AMOUNT, NOTE))
        submission = TenderSubmission.objects.get()
        with connection.cursor() as cursor:  # base brute
            cursor.execute('SELECT * FROM tenders_tendersubmission')
            raw = repr(cursor.fetchall()) + repr([column[0] for column in cursor.description])
        for secret in (AMOUNT, NOTE, 'SENTINELLE'):
            self.assertNotIn(secret, raw)
        column_names = [column[0] for column in connection.introspection.get_table_description(
            connection.cursor(), 'tenders_tendersubmission')]
        self.assertFalse({'amount', 'currency', 'note'} & set(column_names))
        self.assertTrue(submission.document.name.startswith('bids/') and submission.document.name.endswith('.enc'))
        stored = self.stored_bytes(submission)
        self.assertFalse(stored.startswith(b'%PDF'))
        self.assertNotIn(b'%PDF', stored)
        self.assertNotIn(b'Catalog', stored)
        self.assertEqual((submission.key_version, bool(submission.wrapped_dek)), ('dev', True))

    def test_owner_reads_and_downloads_after_closing_with_audit(self):
        sub_id = self.submit().json()['id']
        self.close()
        owner = self.as_user(self.owner)
        listing = owner.get(self.org_url('tender_org_submissions'))
        row = listing.json()['results'][0]
        self.assertEqual((row['amount'], row['currency'], row['note']), (AMOUNT, 'USD', NOTE))
        read = AuditLog.objects.get(action='TENDER_SUBMISSIONS_READ')
        self.assertEqual((read.actor, read.details, read.target_id), (self.owner, 'plis=1', self.tender.pk))
        download = owner.get(reverse('tender_document', args=[sub_id]))
        self.assertEqual((download.status_code, b''.join(download.streaming_content)), (200, PDF))
        self.assertEqual(download['Cache-Control'], 'private, no-store')
        self.assertEqual(download['Content-Type'], 'application/pdf')
        self.assertTrue(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED', actor=self.owner).exists())

    def test_bidder_downloads_own_document_before_closing_and_it_is_logged(self):
        sub_id = self.submit().json()['id']
        download = self.as_user(self.bidder, self.bidder_org).get(reverse('tender_document', args=[sub_id]))
        self.assertEqual((download.status_code, b''.join(download.streaming_content)), (200, PDF))
        self.assertEqual(download['X-Accel-Buffering'], 'no')  # pas de copie du PDF déchiffré dans proxy_temp_path
        entry = AuditLog.objects.get(action='TENDER_SUBMISSION_DOWNLOADED')
        self.assertEqual(entry.actor, self.bidder)
        own = self.as_user(self.bidder, self.bidder_org).get(reverse('tender_my_submission', args=[self.tender.pk]))
        self.assertEqual((own.json()['amount'], own.json()['note']), (AMOUNT, NOTE))

    def test_sealing_is_unchanged_and_nothing_is_decrypted_while_sealed(self):
        sub_id = self.submit().json()['id']
        owner = self.as_user(self.owner)
        self.assertEqual(owner.get(self.org_url('tender_org_submissions')).json()['code'], 'submissions_sealed')
        self.assertEqual(owner.get(reverse('tender_document', args=[sub_id])).json()['code'], 'submissions_sealed')
        self.assertFalse(AuditLog.objects.filter(action__in=(
            'TENDER_SUBMISSIONS_READ', 'TENDER_SUBMISSION_DOWNLOADED')).exists())
        self.assertFalse(AuditLog.objects.filter(action__startswith='TENDER_DECRYPT_FAILED').exists())

    def test_blob_copied_onto_another_submission_degrades_that_row_only(self):
        self.submit()
        self.submit(self.provider_user, self.provider)
        first, second = TenderSubmission.objects.order_by('submitted_at')
        TenderSubmission.objects.filter(pk=second.pk).update(
            payload_enc=first.payload_enc, wrapped_dek=first.wrapped_dek, key_version=first.key_version,
        )
        self.close()
        response = self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
        self.assertEqual(response.status_code, 200, response.content)
        rows = {row['id']: row for row in response.json()['results']}
        self.assertEqual((rows[str(first.pk)]['unreadable'], rows[str(first.pk)]['amount']), (False, AMOUNT))
        broken = rows[str(second.pk)]
        self.assertEqual((broken['unreadable'], broken['amount'], broken['currency'], broken['note']),
                         (True, None, None, None))
        failure = AuditLog.objects.get(action='TENDER_DECRYPT_FAILED_RECEIVED', target_id=second.pk)
        # La clé enveloppée recopiée est liée à la première soumission : l'échec survient dès l'enveloppe.
        self.assertEqual((failure.actor, failure.details), (self.owner, 'usage=received cause=cle'))
        read = AuditLog.objects.get(action='TENDER_SUBMISSIONS_READ')
        self.assertEqual(read.details, 'plis=1')
        # Même ligne relue dans la minute par le même lecteur : pas de nouveau bruit d'audit.
        self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
        self.assertEqual(AuditLog.objects.filter(action='TENDER_DECRYPT_FAILED_RECEIVED', target_id=second.pk).count(), 1)
        # La clé enveloppée propre à la ligne ne suffit pas non plus : le blob est lié à sa soumission.
        TenderSubmission.objects.filter(pk=second.pk).update(wrapped_dek=second.wrapped_dek)
        with self.assertRaises(CodedAPIException) as caught:
            services.read_submission_content(TenderSubmission.objects.get(pk=second.pk), 'received')
        self.assertEqual(caught.exception.status_code, 503)
        system_failure = AuditLog.objects.get(action='TENDER_DECRYPT_FAILED_RECEIVED', actor=None)
        self.assertEqual(system_failure.details, 'usage=received cause=etiquette')

    def test_own_list_degrades_a_corrupted_submission(self):
        self.submit()
        TenderSubmission.objects.update(payload_enc='AAAA')
        response = self.as_user(self.bidder, self.bidder_org).get(reverse('tender_my_submissions'))
        self.assertEqual(response.status_code, 200, response.content)
        row = response.json()['results'][0]
        self.assertEqual((row['unreadable'], row['amount'], row['note']), (True, None, None))
        self.assertTrue(row['document_url'])

    def test_blob_bound_to_the_bidder_context(self):
        self.submit()
        TenderSubmission.objects.update(bidder_context_id=uuid.uuid4())
        with self.assertRaises(CodedAPIException):
            services.read_submission_content(TenderSubmission.objects.get(), 'own')

    def test_file_copied_onto_another_submission_fails(self):
        self.submit()
        self.submit(self.provider_user, self.provider)
        first, second = TenderSubmission.objects.order_by('submitted_at')
        storage = second.document.storage
        storage.delete(second.document.name)
        storage.save(second.document.name, ContentFile(self.stored_bytes(first)))
        self.close()
        download = self.as_user(self.owner).get(reverse('tender_document', args=[second.pk]))
        self.assertEqual((download.status_code, download.json()['code']), (503, 'submission_unreadable'))

    def test_lost_key_gives_503_and_a_clean_audit_entry(self):
        sub_id = self.submit().json()['id']
        self.close()
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'):
            response = self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
            download = self.as_user(self.owner).get(reverse('tender_document', args=[sub_id]))
        self.assertEqual(response.status_code, 200)  # liste dégradée
        self.assertTrue(response.json()['results'][0]['unreadable'])
        self.assertEqual((download.status_code, download.json()['code']), (503, 'submission_unreadable'))
        for item in (response, download):
            for secret in (AMOUNT, NOTE, KEY_V1):
                self.assertNotIn(secret, item.content.decode())
        failures = AuditLog.objects.filter(action__startswith='TENDER_DECRYPT_FAILED')
        # Une entrée par (acteur, soumission, usage) : la liste, puis le téléchargement.
        self.assertEqual(
            sorted(failures.values_list('action', 'actor', 'details')),
            [('TENDER_DECRYPT_FAILED_DOCUMENT', self.owner.pk, 'usage=document cause=cle'),
             ('TENDER_DECRYPT_FAILED_RECEIVED', self.owner.pk, 'usage=received cause=cle')],
        )
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED').exists())
        for entry in failures:
            self.assertNotIn(AMOUNT, entry.details)
        for item in (response, download):  # la cause n'est que dans l'audit
            for word in ('cause', 'etiquette', 'legacy'):
                self.assertNotIn(word, item.content.decode())

    def test_no_plaintext_in_audit_or_outbox(self):
        from apps.platform_core.models import OutboxEvent

        self.submit()
        self.close()
        self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
        for entry in AuditLog.objects.all():
            self.assertNotIn(AMOUNT, entry.details)
            self.assertNotIn(NOTE, entry.details)
        for event in OutboxEvent.objects.all():
            self.assertNotIn(AMOUNT, str(event.payload))
            self.assertNotIn(NOTE, str(event.payload))

    def test_replacement_uses_a_new_key_and_removes_the_old_file(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.submit()
        first = TenderSubmission.objects.get()
        old_name, old_dek = first.document.name, first.wrapped_dek
        with self.captureOnCommitCallbacks(execute=True):
            response = self.submit(amount='100.00', note='Nouvelle offre')
        self.assertEqual((response.status_code, response.json()['amount'], response.json()['note']),
                         (200, '100.00', 'Nouvelle offre'))
        second = TenderSubmission.objects.get()
        self.assertNotEqual(second.wrapped_dek, old_dek)
        self.assertNotEqual(second.document.name, old_name)
        self.assertFalse(second.document.storage.exists(old_name))
        self.assertTrue(second.document.storage.exists(second.document.name))

    def test_withdrawal_removes_row_and_file(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.submit()
        name = TenderSubmission.objects.get().document.name
        storage = PrivateDocumentStorage()
        with self.captureOnCommitCallbacks(execute=True):
            self.as_user(self.bidder, self.bidder_org).delete(reverse('tender_my_submission', args=[self.tender.pk]))
        self.assertFalse(TenderSubmission.objects.exists())
        self.assertFalse(storage.exists(name))

    def test_invalid_input_writes_no_file(self):
        before = set(PrivateDocumentStorage().listdir('bids')[1]) if PrivateDocumentStorage().exists('bids') else set()
        response = self.submit(document=pdf(b'pas un pdf'))
        self.assertEqual(response.status_code, 400)
        after = set(PrivateDocumentStorage().listdir('bids')[1]) if PrivateDocumentStorage().exists('bids') else set()
        self.assertEqual(before, after)

    def test_rotation_command_rewraps_without_touching_files(self):
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'):
            self.submit()
            self.submit(self.provider_user, self.provider)
        before = {s.pk: (s.document.name, self.stored_bytes(s), s.payload_enc, s.wrapped_dek)
                  for s in TenderSubmission.objects.all()}
        both = dict(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2},v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v2')
        with override_settings(**both):
            out = io.StringIO()
            call_command('rotate_tender_keys', '--report', stdout=out)
            self.assertIn('v1 : 2', out.getvalue())
            call_command('rotate_tender_keys', '--dry-run', stdout=io.StringIO())
            self.assertEqual(set(TenderSubmission.objects.values_list('key_version', flat=True)), {'v1'})
            out = io.StringIO()
            call_command('rotate_tender_keys', stdout=out)
            self.assertIn('réenveloppées : 2', out.getvalue())
            again = io.StringIO()
            call_command('rotate_tender_keys', stdout=again)
            self.assertIn('réenveloppées : 0', again.getvalue())
            self.assertEqual(set(TenderSubmission.objects.values_list('key_version', flat=True)), {'v2'})
        rows = list(TenderSubmission.objects.all())
        for row in rows:
            name, data, payload, wrapped = before[row.pk]
            self.assertEqual((row.document.name, self.stored_bytes(row), row.payload_enc), (name, data, payload))
            self.assertNotEqual(row.wrapped_dek, wrapped)
        self.close()
        # v1 retirée de l'environnement : tout reste lisible, car la DEK est désormais sous v2.
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v2'):
            response = self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual({r['note'] for r in response.json()['results']}, {NOTE})
        entry = AuditLog.objects.get(action='TENDER_KEYS_ROTATED')
        self.assertEqual((entry.actor, entry.details), (None, 'de=v1 vers=v2 nombre=2'))

    def test_full_rotation_renews_data_keys_and_rewrites_files(self):
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'):
            with self.captureOnCommitCallbacks(execute=True):
                self.submit()
        before = TenderSubmission.objects.get()
        old_name, old_bytes = before.document.name, self.stored_bytes(before)
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2},v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v2'):
            with self.captureOnCommitCallbacks(execute=True):
                call_command('rotate_tender_keys', '--full', stdout=io.StringIO())
        after = TenderSubmission.objects.get()
        self.assertEqual(after.key_version, 'v2')
        self.assertNotEqual((after.document.name, after.payload_enc, after.wrapped_dek),
                            (old_name, before.payload_enc, before.wrapped_dek))
        self.assertNotEqual(self.stored_bytes(after), old_bytes)
        self.assertFalse(after.document.storage.exists(old_name))
        entry = AuditLog.objects.get(action='TENDER_KEYS_ROTATED')
        self.assertEqual(entry.details, 'complète vers=v2 nombre=1')
        self.close()
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v2'):
            row = self.as_user(self.owner).get(self.org_url('tender_org_submissions')).json()['results'][0]
            self.assertEqual((row['amount'], row['note'], row['unreadable']), (AMOUNT, NOTE, False))
            download = self.as_user(self.owner).get(reverse('tender_document', args=[after.pk]))
            self.assertEqual(b''.join(download.streaming_content), PDF)

    def test_save_failure_removes_the_encrypted_file(self):
        storage = PrivateDocumentStorage()
        before = set(storage.listdir('bids')[1]) if storage.exists('bids') else set()
        with mock.patch.object(TenderSubmission, 'save', side_effect=RuntimeError('échec disque simulé')):
            with self.assertRaises(RuntimeError):
                self.submit()
        after = set(storage.listdir('bids')[1]) if storage.exists('bids') else set()
        self.assertEqual(before, after)
        self.assertFalse(TenderSubmission.objects.exists())

    def test_retiring_an_old_key_still_in_use_is_detected_by_the_command(self):
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}', TENDER_ENCRYPTION_ACTIVE='v1'):
            self.submit()
        with override_settings(TENDER_ENCRYPTION_KEYS=f'v2:{KEY_V2}', TENDER_ENCRYPTION_ACTIVE='v2'):
            with self.assertRaises(CommandError):
                call_command('rotate_tender_keys', stdout=io.StringIO())


    def test_document_download_never_answers_406_whatever_the_accept_header(self):
        sub_id = self.submit().json()['id']
        url, missing_url = reverse('tender_document', args=[sub_id]), reverse('tender_document', args=[uuid.uuid4()])
        bidder = self.as_user(self.bidder, self.bidder_org)
        accepts = ('application/pdf', 'application/pdf, application/json')
        for accept in accepts:
            ok = bidder.get(url, HTTP_ACCEPT=accept)
            self.assertEqual((ok.status_code, ok['Content-Type'], b''.join(ok.streaming_content)),
                             (200, 'application/pdf', PDF), accept)
            missing = bidder.get(missing_url, HTTP_ACCEPT=accept)
            self.assertEqual((missing.status_code, missing['Content-Type'], missing.json()['code']),
                             (404, 'application/json', 'submission_not_found'), accept)
            anonymous = self.anon.get(url, HTTP_ACCEPT=accept)
            self.assertEqual((anonymous.status_code, anonymous['Content-Type']), (401, 'application/json'), accept)
        TenderSubmission.objects.update(wrapped_dek='')  # illisible
        for accept in accepts:
            broken = bidder.get(url, HTTP_ACCEPT=accept)
            self.assertEqual((broken.status_code, broken['Content-Type'], broken.json()['code']),
                             (503, 'application/json', 'submission_unreadable'), accept)

    def test_submission_fields_are_hidden_from_error_reports(self):
        seen = {}

        def capture(view, request, tender_id):
            seen['request'] = request._request
            return Response(status=204)

        with mock.patch.object(views.SubmitView, 'post', capture):
            self.submit()
        django_request = seen['request']
        self.assertEqual(set(django_request.sensitive_post_parameters), {'amount', 'currency', 'note'})
        report_filter = SafeExceptionReporterFilter()
        cleansed = report_filter.get_post_parameters(django_request)
        for field in ('amount', 'currency', 'note'):
            self.assertEqual(cleansed[field], report_filter.cleansed_substitute)
        self.assertNotIn(AMOUNT, str(dict(cleansed)))
        self.assertNotIn(NOTE, str(dict(cleansed)))

    def test_a_failing_audit_never_hides_the_original_error(self):
        with override_settings(**ONLY_V1):
            self.submit()
            self.submit(self.provider_user, self.provider)
        audit_down = mock.patch.object(key_migration, 'record_audit', side_effect=RuntimeError("Audit indisponible."))
        with override_settings(**V2_ACTIVE), failing_on_call(key_migration, 'save_durably', 2), audit_down, \
                self.assertLogs('apps.tenders.key_migration', level='ERROR') as logs:
            with self.assertRaises(OSError):  # l'erreur de traitement, pas celle de l'audit
                call_command('rotate_tender_keys', '--full', stdout=io.StringIO())
        self.assertIn('TENDER_KEYS_ROTATED', logs.output[0])
        # Sans erreur de traitement, l'échec de l'audit fait échouer la commande (pas de trace manquante silencieuse).
        with override_settings(**V2_ACTIVE), audit_down, self.assertLogs('apps.tenders.key_migration', level='ERROR'):
            with self.assertRaises(RuntimeError):
                call_command('rotate_tender_keys', '--full', stdout=io.StringIO())

    def test_report_lists_unreferenced_bid_files(self):
        self.submit()
        referenced = TenderSubmission.objects.get().document.name
        storage = PrivateDocumentStorage()
        stray = storage.save(f'bids/orphelin-{uuid.uuid4().hex}.enc', ContentFile(b'reste'))
        self.addCleanup(storage.delete, stray)
        out = io.StringIO()
        call_command('rotate_tender_keys', '--report', stdout=out)
        lines = out.getvalue().splitlines()
        self.assertIn(f'  {stray}', lines)
        self.assertNotIn(f'  {referenced}', lines)
        self.assertTrue(any(line.startswith('Fichiers bids/ non référencés : ') for line in lines))

    def test_full_rotation_leaves_alone_a_submission_replaced_during_the_rotation(self):
        with override_settings(**ONLY_V1):
            self.submit()
        before = TenderSubmission.objects.get()
        storage = PrivateDocumentStorage()
        files_before = set(storage.listdir('bids')[1])
        real_new_dek, raced = crypto.new_dek, []

        def racing_new_dek():  # dépôt remplacé entre la lecture de la ligne et sa mise à jour par --full
            if not raced:
                raced.append(None)  # avant le dépôt, qui appelle lui-même new_dek
                raced[0] = self.submit(amount='100.00', note='Offre remplacée')
            return real_new_dek()

        with override_settings(**V2_ACTIVE), mock.patch.object(crypto, 'new_dek', side_effect=racing_new_dek):
            out = io.StringIO()
            call_command('rotate_tender_keys', '--full', stdout=out)
        self.assertEqual(raced[0].status_code, 200, raced[0].content)
        self.assertIn('réenveloppées : 0', out.getvalue())
        self.assertIn('modifiées pendant la rotation : 1', out.getvalue())
        after = TenderSubmission.objects.get()
        self.assertNotEqual((after.wrapped_dek, after.document.name), (before.wrapped_dek, before.document.name))
        with override_settings(**V2_ACTIVE):
            self.assertEqual(services.read_submission_content(after, 'own')['note'], 'Offre remplacée')
            self.assertEqual(services.open_document(after), PDF)
        # Aucun fichier laissé par la rotation : seul le fichier du nouveau dépôt s'ajoute.
        self.assertEqual(set(storage.listdir('bids')[1]) - files_before, {after.document.name.split('/', 1)[1]})
        self.assertFalse(AuditLog.objects.filter(action='TENDER_KEYS_ROTATED').exists())

    def test_an_interrupted_full_rotation_still_writes_its_audit(self):
        with override_settings(**ONLY_V1):
            self.submit()
            self.submit(self.provider_user, self.provider)
        with override_settings(**V2_ACTIVE), failing_on_call(key_migration, 'save_durably', 2):
            with self.assertRaises(OSError):
                call_command('rotate_tender_keys', '--full', stdout=io.StringIO())
        entry = AuditLog.objects.get(action='TENDER_KEYS_ROTATED')
        self.assertEqual(entry.details, 'complète vers=v2 nombre=1 interrompue=oui')
        self.assertEqual(sorted(TenderSubmission.objects.values_list('key_version', flat=True)), ['v1', 'v2'])

    def test_the_name_returned_by_the_storage_is_the_one_referenced(self):
        original = PrivateDocumentStorage.get_available_name

        def renamed(storage, name, max_length=None):
            return original(storage, name.replace('.enc', '-r.enc'), max_length=max_length)

        with mock.patch.object(PrivateDocumentStorage, 'get_available_name', renamed):
            with override_settings(**ONLY_V1):
                self.submit()
            first = TenderSubmission.objects.get()
            self.assertTrue(first.document.name.endswith('-r.enc'))
            with override_settings(**V2_ACTIVE):
                self.assertEqual(services.open_document(first), PDF)
                call_command('rotate_tender_keys', '--full', stdout=io.StringIO())
                rotated = TenderSubmission.objects.get()
                self.assertTrue(rotated.document.name.endswith('-r.enc'))
                self.assertNotEqual(rotated.document.name, first.document.name)
                self.assertEqual(services.open_document(rotated), PDF)

    def test_replacement_with_a_failed_deletion_of_the_old_file_keeps_the_deposit(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.submit()
        old_name = TenderSubmission.objects.get().document.name
        with failing_delete_for({old_name}), self.assertLogs('django.test', level='ERROR'):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.submit(amount='100.00', note='Nouvelle offre')
        self.assertEqual(response.status_code, 200, response.content)
        replaced = TenderSubmission.objects.get()
        self.assertEqual(services.open_document(replaced), PDF)
        self.assertTrue(PrivateDocumentStorage().exists(old_name))  # orphelin, listé par --report
        PrivateDocumentStorage().delete(old_name)

    def test_only_unreadable_degrades_a_row_other_errors_propagate(self):
        self.submit()
        submission = TenderSubmission.objects.get()
        other = CodedAPIException("Autre refus.", 'other_refusal')
        with mock.patch.object(services, 'read_submission_content', side_effect=other):
            with self.assertRaises(CodedAPIException) as caught:
                services.own_contents(self.bidder, [submission])
        self.assertEqual(caught.exception.get_codes(), 'other_refusal')
        with mock.patch.object(services, 'read_submission_content', side_effect=services.submission_unreadable()):
            self.assertEqual(services.own_contents(self.bidder, [submission]), {submission.pk: None})

    def test_decrypt_failure_audit_has_actor_usage_and_cause_once_per_reader_and_usage(self):
        sub_id = self.submit().json()['id']
        admin = self.member(self.org, 'admin2@example.com', 'ADMIN')
        TenderSubmission.objects.update(wrapped_dek='')  # ligne restée en clair : cause « legacy »
        bidder = self.as_user(self.bidder, self.bidder_org)
        own = bidder.get(reverse('tender_my_submission', args=[self.tender.pk]))
        self.assertEqual((own.status_code, own.json()['unreadable'], own.json()['amount']), (200, True, None))
        self.assertEqual(bidder.get(reverse('tender_my_submissions')).status_code, 200)  # même lecteur, même usage
        self.close()
        for user in (self.owner, self.owner, admin):
            self.assertEqual(self.as_user(user).get(self.org_url('tender_org_submissions')).status_code, 200)
        download = self.as_user(self.owner).get(reverse('tender_document', args=[sub_id]))
        self.assertEqual((download.status_code, download.json()), (503, {
            'detail': str(services.submission_unreadable().detail), 'code': 'submission_unreadable',
        }))  # aucune cause ni détail technique dans l'API
        rows = sorted(
            (action, str(actor), details) for action, actor, details in
            AuditLog.objects.filter(action__startswith='TENDER_DECRYPT_FAILED').values_list('action', 'actor', 'details')
        )
        self.assertEqual(rows, sorted([
            ('TENDER_DECRYPT_FAILED_OWN', str(self.bidder.pk), 'usage=own cause=legacy'),
            ('TENDER_DECRYPT_FAILED_RECEIVED', str(self.owner.pk), 'usage=received cause=legacy'),
            ('TENDER_DECRYPT_FAILED_RECEIVED', str(admin.pk), 'usage=received cause=legacy'),
            ('TENDER_DECRYPT_FAILED_DOCUMENT', str(self.owner.pk), 'usage=document cause=legacy'),
        ]))


class FullRotationCommitTests(TransactionTestCase):
    """`--full` hors transaction englobante : la suppression de l'ancien fichier s'exécute vraiment après validation."""

    def setUp(self):
        tender = Tender.objects.create(
            organization_id=uuid.uuid4(), reference='AO-ROT', title='Rotation', description='x',
            closes_at=timezone.now() + timedelta(days=1),
        )
        with override_settings(**ONLY_V1):
            self.submission = TenderSubmission(
                tender=tender, bidder_context_type='ORGANIZATION', bidder_context_id=uuid.uuid4(),
                receipt_reference='SOU-ROT1', document_sha256='0' * 64, submitted_at=timezone.now(),
            )
            services._seal_into(self.submission, Decimal('10.00'), 'USD', 'Note', pdf())
            self.submission.save()

    def test_a_failed_deletion_of_the_old_file_never_removes_the_new_one(self):
        storage, old_name = PrivateDocumentStorage(), self.submission.document.name
        out = io.StringIO()
        with override_settings(**V2_ACTIVE), failing_delete_for({old_name}), \
                self.assertLogs('django.db.backends.base', level='ERROR'):
            call_command('rotate_tender_keys', '--full', stdout=out)
        self.assertIn('réenveloppées : 1', out.getvalue())
        rotated = TenderSubmission.objects.get()
        self.assertEqual(rotated.key_version, 'v2')
        self.assertNotEqual(rotated.document.name, old_name)
        self.assertTrue(storage.exists(rotated.document.name))
        with override_settings(**ONLY_V2):
            self.assertEqual(services.open_document(rotated), PDF)
            self.assertEqual(services.read_submission_content(rotated, 'own')['amount'], Decimal('10.00'))
        self.assertTrue(storage.exists(old_name))  # orphelin, listé par --report
        report = io.StringIO()
        call_command('rotate_tender_keys', '--report', stdout=report)
        self.assertIn(f'  {old_name}', report.getvalue().splitlines())
        storage.delete(old_name)


class LegacyMigrationTests(TransactionTestCase):
    """Base avec soumissions en clair (état 0003) : commande de rechiffrement, garde de la migration 0004, retour."""

    LEGACY = ('tenders', '0003_submission_encryption_fields')
    HEAD = ('tenders', '0004_drop_plaintext_bid_columns')

    def migrate_to(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def setUp(self):
        self.apps = self.migrate_to(self.LEGACY)
        self.addCleanup(self.migrate_forward)
        self.storage = PrivateDocumentStorage()
        tender_model = self.apps.get_model('tenders', 'Tender')
        self.tender = tender_model.objects.create(
            organization_id=uuid.uuid4(), reference='AO-LEG', title='Ancien appel', description='x',
            closes_at=timezone.now() - timedelta(days=1),
        )
        self.rows = [self.legacy_row(i) for i in range(2)]

    def migrate_forward(self):
        if self.HEAD not in MigrationExecutor(connection).loader.applied_migrations:
            self.apps.get_model('tenders', 'TenderSubmission').objects.all().delete()  # la garde refuserait le clair
        call_command('migrate', 'tenders', verbosity=0)

    def legacy_row(self, index, with_file=True):
        model = self.apps.get_model('tenders', 'TenderSubmission')
        name = f'bids/legacy-{uuid.uuid4().hex}.pdf'
        if with_file:
            self.storage.save(name, ContentFile(PDF + bytes([index])))
        return model.objects.create(
            tender=self.tender, bidder_context_type='ORGANIZATION', bidder_context_id=uuid.uuid4(),
            receipt_reference=f'SOU-LEG{index}{uuid.uuid4().hex[:4].upper()}', amount=Decimal('1500.50'),
            currency='USD', note=f'Note ancienne {index} SENTINELLE', document=name, document_sha256='0' * 64,
            submitted_at=timezone.now(),
        )

    def run_command(self, *args):
        out = io.StringIO()
        call_command('encrypt_tender_submissions', *args, stdout=out)
        return out.getvalue()

    def test_guard_refuses_plaintext_then_command_then_migration_applies(self):
        with self.assertRaises(RuntimeError) as caught:
            self.migrate_to(self.HEAD)
        self.assertIn('encrypt_tender_submissions', str(caught.exception))
        self.assertIn('2 soumission(s)', str(caught.exception))
        self.assertIn('ne sont pas chiffrées', str(caught.exception))
        self.assertNotIn('contenu chiffré vide', str(caught.exception))
        dry = self.run_command('--dry-run')
        self.assertIn('À chiffrer : 2', dry)
        model = self.apps.get_model('tenders', 'TenderSubmission')
        self.assertEqual(model.objects.filter(wrapped_dek='').count(), 2)  # dry-run : rien écrit
        old_names = [r.document.name for r in model.objects.all()]
        self.assertIn('Chiffrées : 2', self.run_command())
        self.assertEqual(AuditLog.objects.get(action='TENDER_SUBMISSIONS_ENCRYPTED').details, 'chiffrées=2')
        self.assertIn('Chiffrées : 0', self.run_command())  # idempotente
        for name in old_names:
            self.assertFalse(self.storage.exists(name))
        for row in model.objects.all():
            self.assertEqual((row.amount, row.note, row.currency), (None, '', ''))
            self.assertTrue(row.document.name.endswith('.enc'))
            with self.storage.open(row.document.name, 'rb') as handle:
                self.assertNotIn(b'%PDF', handle.read())
        self.migrate_to(self.HEAD)
        contents = [services.read_submission_content(s, 'own') for s in TenderSubmission.objects.order_by('receipt_reference')]
        self.assertEqual([c['amount'] for c in contents], [Decimal('1500.50')] * 2)
        self.assertTrue(all('SENTINELLE' in c['note'] for c in contents))
        sub = TenderSubmission.objects.first()
        self.assertEqual(services.open_document(sub)[:5], b'%PDF-')

    def test_missing_file_leaves_the_row_untouched_and_others_are_encrypted(self):
        broken = self.legacy_row(9, with_file=False)
        with self.assertRaises(CommandError):
            self.run_command()
        model = self.apps.get_model('tenders', 'TenderSubmission')
        row = model.objects.get(pk=broken.pk)
        self.assertEqual((row.wrapped_dek, row.amount, row.note), ('', Decimal('1500.50'), broken.note))
        self.assertEqual(model.objects.exclude(wrapped_dek='').count(), 2)

    def test_reverse_restores_plaintext_and_can_be_reencrypted(self):
        self.run_command()
        model = self.apps.get_model('tenders', 'TenderSubmission')
        with self.assertRaises(CommandError):  # confirmation explicite obligatoire
            call_command('encrypt_tender_submissions', '--reverse', stdout=io.StringIO())
        call_command('encrypt_tender_submissions', '--reverse', '--yes', stdout=io.StringIO())
        self.assertTrue(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_DECRYPTED_REVERSE').exists())
        for row in model.objects.all():
            self.assertEqual((row.amount, row.wrapped_dek, row.payload_enc), (Decimal('1500.50'), '', ''))
            self.assertTrue(row.document.name.endswith('.pdf'))
            with self.storage.open(row.document.name, 'rb') as handle:
                self.assertTrue(handle.read().startswith(b'%PDF-'))
        self.assertIn('Chiffrées : 2', self.run_command())

    def test_reverse_refused_in_production(self):
        with override_settings(DJANGO_ENV='production', TENDER_ENCRYPTION_KEYS=f'v1:{KEY_V1}'):
            with self.assertRaises(CommandError):
                call_command('encrypt_tender_submissions', '--reverse', '--yes', stdout=io.StringIO())

    def test_fresh_database_applies_both_migrations(self):
        self.apps.get_model('tenders', 'TenderSubmission').objects.all().delete()
        self.migrate_to(self.HEAD)
        self.assertIn('Chiffrées : 0', self.run_command())

    def test_dry_run_writes_nothing(self):
        model = self.apps.get_model('tenders', 'TenderSubmission')
        before = {r.pk: (r.document.name, r.amount, r.note) for r in model.objects.all()}
        names = {name for name, _, _ in before.values()}
        self.assertIn('À chiffrer : 2', self.run_command('--dry-run'))
        self.assertEqual({r.pk: (r.document.name, r.amount, r.note) for r in model.objects.all()}, before)
        self.assertEqual(model.objects.exclude(wrapped_dek='').count(), 0)
        self.assertTrue(all(self.storage.exists(name) for name in names))
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_ENCRYPTED').exists())

    def test_deposit_is_possible_during_the_0003_window(self):
        """Après 0003 et avant 0004, le code courant (qui ignore amount/currency/note) doit pouvoir insérer."""
        submission = TenderSubmission(
            tender_id=self.tender.pk, bidder_context_type='ORGANIZATION', bidder_context_id=uuid.uuid4(),
            receipt_reference='SOU-FENETRE1', document_sha256='0' * 64, submitted_at=timezone.now(),
        )
        services._seal_into(submission, Decimal('77.00'), 'CDF', 'Dépôt en fenêtre', pdf())
        submission.save()
        self.assertIn('Chiffrées : 2', self.run_command())  # les anciennes lignes seulement
        self.migrate_to(self.HEAD)
        content = services.read_submission_content(TenderSubmission.objects.get(receipt_reference='SOU-FENETRE1'), 'own')
        self.assertEqual((content['amount'], content['currency']), (Decimal('77.00'), 'CDF'))

    def test_guard_also_refuses_a_row_without_payload(self):
        submission = TenderSubmission(
            tender_id=self.tender.pk, bidder_context_type='ORGANIZATION', bidder_context_id=uuid.uuid4(),
            receipt_reference='SOU-SANSPLI1', document_sha256='0' * 64, submitted_at=timezone.now(),
            wrapped_dek='x' * 10, document='bids/x.enc',
        )
        submission.save()
        self.run_command()
        with self.assertRaises(RuntimeError) as caught:
            self.migrate_to(self.HEAD)
        self.assertIn('1 soumission(s) ont une clé de données mais un contenu chiffré vide', str(caught.exception))
        self.assertNotIn('ne sont pas chiffrées', str(caught.exception))

    def test_reverse_of_0004_is_refused_outside_dev_and_test_before_any_schema_change(self):
        self.apps.get_model('tenders', 'TenderSubmission').objects.all().delete()
        self.migrate_to(self.HEAD)
        with override_settings(DJANGO_ENV='production'), \
                mock.patch.object(migrations.RemoveField, 'database_backwards') as recreate_column:
            with self.assertRaises(RuntimeError) as caught:
                self.migrate_to(self.LEGACY)
        self.assertIn('refusé hors dev/test', str(caught.exception))
        recreate_column.assert_not_called()  # refus avant tout DDL (MySQL : DDL non transactionnel)
        self.assertIn(self.HEAD, MigrationExecutor(connection).loader.applied_migrations)
        with connection.cursor() as cursor:
            columns = {c.name for c in connection.introspection.get_table_description(cursor, 'tenders_tendersubmission')}
        self.assertFalse({'amount', 'currency', 'note'} & columns)

    def test_reverse_of_0003_is_refused_while_encrypted_rows_remain_before_any_schema_change(self):
        before_0003 = ('tenders', '0002_tender_lock_seq')
        self.run_command()  # lignes chiffrées
        with mock.patch.object(migrations.AlterField, 'database_backwards') as alter_back, \
                mock.patch.object(migrations.AddField, 'database_backwards') as drop_column:
            with self.assertRaises(RuntimeError) as caught:
                self.migrate_to(before_0003)
        self.assertIn('2 soumission(s) chiffrée(s)', str(caught.exception))
        alter_back.assert_not_called()  # refus avant tout DDL (MySQL : DDL non transactionnel)
        drop_column.assert_not_called()
        self.assertIn(self.LEGACY, MigrationExecutor(connection).loader.applied_migrations)
        # Après le retour en clair (dev/test), le retour arrière de 0003 passe.
        call_command('encrypt_tender_submissions', '--reverse', '--yes', stdout=io.StringIO())
        self.migrate_to(before_0003)
        self.assertNotIn(self.LEGACY, MigrationExecutor(connection).loader.applied_migrations)
        self.apps = self.migrate_to(self.LEGACY)

    def test_a_failed_deletion_of_the_old_pdf_never_removes_the_new_file(self):
        model = self.apps.get_model('tenders', 'TenderSubmission')
        old_names = {row.document.name for row in model.objects.all()}
        with failing_delete_for(old_names), self.assertLogs('django.db.backends.base', level='ERROR'):
            self.assertIn('Chiffrées : 2', self.run_command())
        for row in model.objects.all():
            self.assertTrue(row.document.name.endswith('.enc') and self.storage.exists(row.document.name))
        self.assertTrue(all(self.storage.exists(name) for name in old_names))  # orphelins
        report = io.StringIO()
        call_command('rotate_tender_keys', '--report', stdout=report)
        for name in old_names:
            self.assertIn(f'  {name}', report.getvalue().splitlines())
        self.migrate_to(self.HEAD)
        for submission in TenderSubmission.objects.all():
            self.assertEqual(services.open_document(submission)[:5], b'%PDF-')
        for name in old_names:
            self.storage.delete(name)

    def test_reverse_with_a_failed_deletion_keeps_the_restored_pdf(self):
        self.run_command()
        model = self.apps.get_model('tenders', 'TenderSubmission')
        encrypted_names = {row.document.name for row in model.objects.all()}
        with failing_delete_for(encrypted_names), self.assertLogs('django.db.backends.base', level='ERROR'):
            call_command('encrypt_tender_submissions', '--reverse', '--yes', stdout=io.StringIO())
        for row in model.objects.all():
            self.assertTrue(row.document.name.endswith('.pdf'))
            with self.storage.open(row.document.name, 'rb') as handle:
                self.assertTrue(handle.read().startswith(b'%PDF-'))
        for name in encrypted_names:
            self.storage.delete(name)

    def test_an_interrupted_run_still_writes_its_audit_and_can_resume(self):
        with failing_on_call(key_migration, 'save_durably', 2):
            with self.assertRaises(OSError):
                self.run_command()
        entry = AuditLog.objects.get(action='TENDER_SUBMISSIONS_ENCRYPTED')
        self.assertEqual(entry.details, 'chiffrées=1 interrompue=oui')
        model = self.apps.get_model('tenders', 'TenderSubmission')
        self.assertEqual(model.objects.exclude(wrapped_dek='').count(), 1)
        self.assertIn('Chiffrées : 1', self.run_command())  # reprise

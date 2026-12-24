"""ECA-02 : chiffrement au repos des soumissions (ADR 0013)."""
import base64
import io
import os
import uuid
from datetime import timedelta
from unittest import mock
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.common.exception_handler import CodedAPIException
from apps.common.private_files import PrivateDocumentStorage
from apps.moderation.models import AuditLog

from . import checks, crypto, services
from .models import TenderSubmission
from .tests import AMOUNT, NOTE, PDF, Base, pdf


def make_key():
    return base64.b64encode(os.urandom(32)).decode()


KEY_V1, KEY_V2 = make_key(), make_key()
ID_A, ID_B, TENDER = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
BIDDER, OTHER_BIDDER = f'ORGANIZATION:{uuid.uuid4()}', f'PROVIDER:{uuid.uuid4()}'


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


class EncryptedSubmissionTests(Base):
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
            'TENDER_SUBMISSIONS_READ', 'TENDER_SUBMISSION_DOWNLOADED', 'TENDER_DECRYPT_FAILED')).exists())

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
        self.assertEqual(AuditLog.objects.filter(action='TENDER_DECRYPT_FAILED', target_id=second.pk).count(), 1)
        read = AuditLog.objects.get(action='TENDER_SUBMISSIONS_READ')
        self.assertEqual(read.details, 'plis=1')
        # Même ligne relue dans la minute : pas de nouveau bruit d'audit.
        self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
        self.assertEqual(AuditLog.objects.filter(action='TENDER_DECRYPT_FAILED', target_id=second.pk).count(), 1)
        # La clé enveloppée propre à la ligne ne suffit pas non plus : le blob est lié à sa soumission.
        TenderSubmission.objects.filter(pk=second.pk).update(wrapped_dek=second.wrapped_dek)
        with self.assertRaises(CodedAPIException) as caught:
            services.read_submission_content(TenderSubmission.objects.get(pk=second.pk), 'received')
        self.assertEqual(caught.exception.status_code, 503)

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
        failures = AuditLog.objects.filter(action='TENDER_DECRYPT_FAILED')
        self.assertEqual(failures.count(), 1)  # une entrée par soumission et par minute
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED').exists())
        for entry in failures:
            self.assertTrue(entry.details.startswith('usage='))
            self.assertNotIn(AMOUNT, entry.details)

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
        self.assertIn('2', str(caught.exception))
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
        with self.assertRaises(RuntimeError):
            self.migrate_to(self.HEAD)

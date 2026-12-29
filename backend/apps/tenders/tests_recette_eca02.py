"""Recette ECA-02 : chiffrement au repos des soumissions d'appels d'offres (ADR 0013, plan ECA-02 §3, §4, §8).

Tests de recette QA, écrits indépendamment des tests du développeur (`tests_encryption.py`) : une preuve par critère
d'acceptation (C1 à C9, numérotation du rapport de recette). Le déchiffrement de contrôle (C1) est refait avec
`cryptography` seule, sans passer par `apps.tenders.crypto`, pour prouver l'algorithme et le format annoncés.
"""
import base64
import contextlib
import hashlib
import io
import json
import logging
import os
import uuid
from datetime import timedelta
from unittest import mock

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models import F
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.views.debug import ExceptionReporter
from rest_framework.test import APIClient

from apps.common.testing_clock import OrderedClockMixin
from apps.moderation.models import AuditLog
from apps.platform_core.models import OutboxEvent

from . import checks, services
from .models import TenderSubmission
from .tests import AMOUNT, NOTE, PDF, Base, pdf

KEY_QA = base64.b64encode(os.urandom(32)).decode()
KEY_OLD = base64.b64encode(os.urandom(32)).decode()
QA = dict(TENDER_ENCRYPTION_KEYS=f'qa:{KEY_QA}', TENDER_ENCRYPTION_ACTIVE='qa')
OLD_ACTIVE = dict(TENDER_ENCRYPTION_KEYS=f'old:{KEY_OLD},qa:{KEY_QA}', TENDER_ENCRYPTION_ACTIVE='old')
BOTH_QA_ACTIVE = dict(TENDER_ENCRYPTION_KEYS=f'qa:{KEY_QA},old:{KEY_OLD}', TENDER_ENCRYPTION_ACTIVE='qa')

BIG_AMOUNT = '123456789012.34'  # 14 chiffres, le maximum du champ
LONG_NOTE = ('Offre détaillée, livraison à Gombe, garantie 24 mois. ÉCHÉANCE-QA ' * 40)[:1990] + ' QA-SECRET'
OWN_KEYS = {
    'id', 'receipt_reference', 'tender', 'amount', 'currency', 'note', 'submitted_at', 'document_sha256',
    'document_url', 'is_awarded', 'unreadable',
}
OWN_TENDER_KEYS = {'id', 'reference', 'title', 'organization', 'closes_at', 'status'}
RECEIVED_KEYS = {
    'id', 'receipt_reference', 'bidder', 'amount', 'currency', 'note', 'submitted_at', 'document_sha256',
    'document_url', 'is_awarded', 'unreadable',
}
UNREADABLE_DETAIL = "Cette soumission est momentanément illisible. Réessayez plus tard ou contactez le support."


def _b64url(text):
    return base64.urlsafe_b64decode(text.encode('ascii'))


def _open_gcm(key, blob, aad):
    """Déchiffrement de contrôle, indépendant du code applicatif : 0x01 | nonce(12) | chiffré | étiquette(16)."""
    assert blob[:1] == b'\x01', "version de format inattendue"
    return AESGCM(key).decrypt(blob[1:13], blob[13:], aad)


class _CaptureAll(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []
        self.setFormatter(logging.Formatter('%(levelname)s %(name)s : %(message)s'))

    def emit(self, record):
        self.records.append(self.format(record))


@contextlib.contextmanager
def capture_every_log():
    """Tous les journaux, y compris des journaux qui ne propagent pas (`django.db.backends.base`, sms)."""
    handler = _CaptureAll()
    names = (None, 'django.db.backends.base', 'apps.identity.sms')
    targets = [logging.getLogger(name) for name in names]
    previous = [(logger, logger.level) for logger in targets]
    for logger in targets:
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
    try:
        yield handler.records
    finally:
        for logger, level in previous:
            logger.removeHandler(handler)
            logger.setLevel(level)


class RecetteBase(Base):
    def stored(self, submission):
        with submission.document.storage.open(submission.document.name, 'rb') as handle:
            return handle.read()

    def overwrite(self, submission, data):
        with open(submission.document.storage.path(submission.document.name), 'wb') as handle:
            handle.write(data)

    def document(self, submission_id):
        return reverse('tender_document', args=[submission_id])

    def raw_table(self):
        with connection.cursor() as cursor:
            cursor.execute('SELECT * FROM tenders_tendersubmission')
            rows = cursor.fetchall()
            names = [column[0] for column in cursor.description]
        return names, rows


@override_settings(**QA)
class ECA02StorageTests(OrderedClockMixin, RecetteBase):
    """C1 : montant, devise, note et PDF chiffrés (AES-256-GCM, DEK par soumission enveloppée par la KEK active)."""

    def test_ECA02_C1_bid_is_stored_as_an_aes256gcm_envelope_and_nothing_is_in_clear(self):
        response = self.submit(amount=BIG_AMOUNT, currency='CDF', note=LONG_NOTE)
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual((body['amount'], body['currency'], body['note'], body['unreadable']),
                         (BIG_AMOUNT, 'CDF', LONG_NOTE, False))
        submission = TenderSubmission.objects.get()

        # Base brute : plus de colonnes en clair, aucune valeur en clair.
        names, rows = self.raw_table()
        self.assertFalse({'amount', 'currency', 'note'} & set(names), names)
        dump = repr(rows)
        for secret in (BIG_AMOUNT, '123456789012', 'QA-SECRET', 'ÉCHÉANCE-QA', 'Gombe'):
            self.assertNotIn(secret, dump)
        self.assertEqual(submission.key_version, 'qa')

        # Contrôle indépendant de l'enveloppe : KEK de 32 octets (AES-256), AAD `dek|<id>`.
        kek = base64.b64decode(KEY_QA)
        self.assertEqual(len(kek), 32)
        sub_id, tender_id = str(submission.pk), str(submission.tender_id)
        bidder = f'ORGANIZATION:{self.bidder_org.pk}'
        wrapped = _b64url(submission.wrapped_dek)
        self.assertEqual(len(wrapped), 1 + 12 + 32 + 16)
        dek = _open_gcm(kek, wrapped, f'dek|{sub_id}'.encode())
        self.assertEqual(len(dek), 32)
        payload = _open_gcm(dek, _b64url(submission.payload_enc), f'{sub_id}|{tender_id}|{bidder}|payload'.encode())
        self.assertEqual(json.loads(payload.decode('utf-8')),
                         {'amount': BIG_AMOUNT, 'currency': 'CDF', 'note': LONG_NOTE})

        # Fichier : `bids/<hex>.enc`, illisible sans la DEK, identique au PDF d'origine une fois déchiffré.
        self.assertRegex(submission.document.name, r'^bids/[0-9a-f]{32}\.enc$')
        stored = self.stored(submission)
        self.assertNotIn(b'%PDF', stored)
        self.assertNotIn(b'Catalog', stored)
        self.assertEqual(_open_gcm(dek, stored, f'{sub_id}|{tender_id}|{bidder}|document'.encode()), PDF)
        self.assertEqual(submission.document_sha256, hashlib.sha256(PDF).hexdigest())  # empreinte en clair (voulu)

    def test_ECA02_C1_each_submission_has_its_own_data_key_and_nonces(self):
        self.submit()
        self.submit(self.provider_user, self.provider)
        first, second = TenderSubmission.objects.order_by('submitted_at', 'id')
        kek = base64.b64decode(KEY_QA)
        deks = [_open_gcm(kek, _b64url(s.wrapped_dek), f'dek|{s.pk}'.encode()) for s in (first, second)]
        self.assertNotEqual(deks[0], deks[1])
        self.assertNotEqual(first.payload_enc, second.payload_enc)
        self.assertNotEqual(self.stored(first), self.stored(second))
        self.assertNotEqual(_b64url(first.payload_enc)[1:13], _b64url(second.payload_enc)[1:13])  # nonces

    def test_ECA02_C1_replacement_renews_the_data_key_and_leaves_no_old_file(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.submit()
        old = TenderSubmission.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            replaced = self.submit(amount='10.00', currency='CDF', note='Deuxième offre QA-SECRET')
        self.assertEqual(replaced.status_code, 200, replaced.content)
        new = TenderSubmission.objects.get()
        self.assertNotEqual((new.wrapped_dek, new.payload_enc, new.document.name),
                            (old.wrapped_dek, old.payload_enc, old.document.name))
        storage = new.document.storage
        self.assertFalse(storage.exists(old.document.name))
        self.assertNotIn('QA-SECRET', repr(self.raw_table()[1]))


@override_settings(**QA)
class ECA02AccessTests(RecetteBase):
    """C2 : lecteurs autorisés inchangés ; contrat d'API inchangé, seul `unreadable` ajouté."""

    def test_ECA02_C2_response_shapes_are_the_previous_contract_plus_unreadable(self):
        created = self.submit(amount='1500')
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(set(created.json()), OWN_KEYS)
        self.assertEqual(set(created.json()['tender']), OWN_TENDER_KEYS)
        self.assertEqual((created.json()['amount'], created.json()['unreadable']), ('1500.00', False))
        self.assertEqual(created['Cache-Control'], 'private, no-store')
        bidder = self.as_user(self.bidder, self.bidder_org)
        one = bidder.get(reverse('tender_my_submission', args=[self.tender.pk]))
        self.assertEqual((one.status_code, set(one.json())), (200, OWN_KEYS))
        mine = bidder.get(reverse('tender_my_submissions'))
        self.assertEqual(mine.status_code, 200)
        self.assertEqual(set(mine.json()['results'][0]), OWN_KEYS)
        self.close()
        received = self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
        self.assertEqual(received.status_code, 200, received.content)
        row = received.json()['results'][0]
        self.assertEqual(set(row), RECEIVED_KEYS)
        self.assertEqual((row['amount'], row['currency'], row['note'], row['unreadable']),
                         ('1500.00', 'USD', NOTE, False))
        self.assertEqual(row['document_url'], f'/api/v1/tenders/submissions/{row["id"]}/document/')

    def test_ECA02_C2_bidder_reads_any_time_emitter_only_after_the_deadline(self):
        sub_id = self.submit().json()['id']
        bidder = self.as_user(self.bidder, self.bidder_org)
        owner = self.as_user(self.owner)
        # Avant la date limite : le soumissionnaire lit et télécharge, l'émetteur ne voit que le nombre de plis.
        self.assertEqual(bidder.get(reverse('tender_my_submission', args=[self.tender.pk])).json()['amount'], AMOUNT)
        self.assertEqual(bidder.get(self.document(sub_id)).status_code, 200)
        sealed = owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual((sealed.status_code, sealed.json()['code'], sealed.json()['submissions_count']),
                         (403, 'submissions_sealed', 1))
        sealed_doc = owner.get(self.document(sub_id))
        self.assertEqual((sealed_doc.status_code, sealed_doc.json()['code']), (403, 'submissions_sealed'))
        for response in (sealed, sealed_doc):
            self.assertNotIn(AMOUNT, response.content.decode())
        self.assertFalse(AuditLog.objects.filter(
            actor=self.owner, action__in=('TENDER_SUBMISSIONS_READ', 'TENDER_SUBMISSION_DOWNLOADED')).exists())
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_OPENED').exists())

        self.close()
        # Après la date limite : l'émetteur (administrateur) lit et télécharge ; ouverture journalisée une fois.
        listing = owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(listing.json()['results'][0]['amount'], AMOUNT)
        download = owner.get(self.document(sub_id))
        self.assertEqual((download.status_code, b''.join(download.streaming_content)), (200, PDF))
        owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_OPENED').count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_READ', actor=self.owner).count(), 2)
        self.assertTrue(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED', actor=self.owner).exists())
        # Le soumissionnaire lit toujours sa propre offre.
        self.assertEqual(bidder.get(reverse('tender_my_submission', args=[self.tender.pk])).json()['note'], NOTE)
        # Personne d'autre : membres non administrateurs, inconnu, autre soumissionnaire, superutilisateur.
        for user, context in ((self.editor, None), (self.analyst, None), (self.stranger, None),
                              (self.provider_user, self.provider), (self.staff, None), (self.bidder_editor, None)):
            client = self.as_user(user, context)
            response = client.get(self.document(sub_id))
            self.assertIn(response.status_code, (403, 404), user.email)
            self.assertNotIn(AMOUNT, response.content.decode())
        for user in (self.editor, self.analyst, self.staff):
            response = self.as_user(user).get(self.org_url('tender_org_submissions'))
            self.assertEqual(response.status_code, 403, user.email)

    def test_ECA02_C2_a_tender_cancelled_before_opening_stays_sealed(self):
        sub_id = self.submit().json()['id']
        owner = self.as_user(self.owner)
        self.assertEqual(owner.post(self.org_url('tender_org_cancel')).status_code, 200)
        self.close()
        for response in (owner.get(self.org_url('tender_org_submissions')), owner.get(self.document(sub_id))):
            self.assertEqual((response.status_code, response.json()['code']), (409, 'tender_cancelled'))
            self.assertNotIn(AMOUNT, response.content.decode())
        own = self.as_user(self.bidder, self.bidder_org).get(reverse('tender_my_submission', args=[self.tender.pk]))
        self.assertEqual((own.status_code, own.json()['amount']), (200, AMOUNT))
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_READ').exists())


@override_settings(**QA)
class ECA02UnreadableTests(RecetteBase):
    """C3 : soumission illisible (clé absente, étiquette altérée, ligne héritée) dégradée ligne par ligne."""

    def setUp(self):
        super().setUp()
        self.org3, self.owner3 = self.organization('Soumissionnaire Trois', 'b3@example.com')
        self.org4, self.owner4 = self.organization('Soumissionnaire Quatre', 'b4@example.com')
        self.assertEqual(self.submit().status_code, 201)  # saine
        self.assertEqual(self.submit(self.provider_user, self.provider).status_code, 201)  # deviendra « héritée »
        with override_settings(**OLD_ACTIVE):
            self.assertEqual(self.submit(self.owner3, self.org3).status_code, 201)  # clé « old » retirée ensuite
        self.assertEqual(self.submit(self.owner4, self.org4).status_code, 201)  # étiquette altérée
        by_context = {s.bidder_context_id: s for s in TenderSubmission.objects.all()}
        self.healthy = by_context[self.bidder_org.pk]
        self.legacy = by_context[self.provider.pk]
        self.missing_key = by_context[self.org3.pk]
        self.tampered = by_context[self.org4.pk]
        TenderSubmission.objects.filter(pk=self.legacy.pk).update(wrapped_dek='', key_version='', payload_enc='')
        blob = bytearray(_b64url(self.tampered.payload_enc))
        blob[-1] ^= 0x01  # dernier octet de l'étiquette GCM
        TenderSubmission.objects.filter(pk=self.tampered.pk).update(
            payload_enc=base64.urlsafe_b64encode(bytes(blob)).decode())
        stored = bytearray(self.stored(self.tampered))
        stored[-1] ^= 0x01
        self.overwrite(self.tampered, bytes(stored))
        self.unreadable_ids = {str(self.legacy.pk), str(self.missing_key.pk), str(self.tampered.pk)}

    def failures(self, action):
        return list(AuditLog.objects.filter(action=action).values_list('target_id', 'actor_id', 'details'))

    def test_ECA02_C3_received_list_degrades_only_the_unreadable_rows(self):
        self.close()
        owner = self.as_user(self.owner)
        response = owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(response.status_code, 200, response.content)
        rows = {row['id']: row for row in response.json()['results']}
        self.assertEqual(len(rows), 4)
        healthy = rows[str(self.healthy.pk)]
        self.assertEqual((healthy['amount'], healthy['currency'], healthy['note'], healthy['unreadable']),
                         (AMOUNT, 'USD', NOTE, False))
        for sub_id in self.unreadable_ids:
            row = rows[sub_id]
            self.assertEqual((row['amount'], row['currency'], row['note'], row['unreadable']),
                             (None, None, None, True), sub_id)
            self.assertEqual(set(row), RECEIVED_KEYS)
            self.assertTrue(row['receipt_reference'] and row['document_url'] and row['bidder']['name'])
        text = response.content.decode()
        for word in ('cause', 'legacy', 'etiquette', '"cle"', 'cle='):
            self.assertNotIn(word, text)
        causes = {target: details for target, _, details in self.failures('TENDER_DECRYPT_FAILED_RECEIVED')}
        self.assertEqual(causes, {
            self.legacy.pk: 'usage=received cause=legacy',
            self.missing_key.pk: 'usage=received cause=cle',
            self.tampered.pk: 'usage=received cause=etiquette',
        })
        self.assertTrue(all(actor == self.owner.pk for _, actor, _ in self.failures('TENDER_DECRYPT_FAILED_RECEIVED')))
        self.assertEqual(AuditLog.objects.get(action='TENDER_SUBMISSIONS_READ').details, 'plis=1')

    def test_ECA02_C3_one_audit_entry_per_actor_submission_usage_and_minute(self):
        self.close()
        owner = self.as_user(self.owner)
        for _ in range(3):
            self.assertEqual(owner.get(self.org_url('tender_org_submissions')).status_code, 200)
        self.assertEqual(len(self.failures('TENDER_DECRYPT_FAILED_RECEIVED')), 3)
        # Un autre administrateur de l'émetteur : ses propres entrées.
        admin = self.member(self.org, 'admin-qa@example.com', 'ADMIN')
        self.as_user(admin).get(self.org_url('tender_org_submissions'))
        self.assertEqual(len(self.failures('TENDER_DECRYPT_FAILED_RECEIVED')), 6)
        # Une minute plus tard, le même lecteur laisse une nouvelle trace.
        AuditLog.objects.filter(action='TENDER_DECRYPT_FAILED_RECEIVED').update(
            created_at=F('created_at') - timedelta(seconds=61))
        owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(len(self.failures('TENDER_DECRYPT_FAILED_RECEIVED')), 9)
        owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(len(self.failures('TENDER_DECRYPT_FAILED_RECEIVED')), 9)

    def test_ECA02_C3_download_of_an_unreadable_submission_is_a_bare_503(self):
        self.close()
        owner = self.as_user(self.owner)
        for sub_id in sorted(self.unreadable_ids):
            for accept in ('application/pdf', 'application/pdf, application/json', 'application/json'):
                response = owner.get(self.document(sub_id), HTTP_ACCEPT=accept)
                self.assertEqual(response.status_code, 503, (sub_id, accept))
                self.assertEqual(response['Content-Type'], 'application/json')
                self.assertEqual(response.json(), {'detail': UNREADABLE_DETAIL, 'code': 'submission_unreadable'})
        documents = self.failures('TENDER_DECRYPT_FAILED_DOCUMENT')
        self.assertEqual(sorted(str(target) for target, _, _ in documents), sorted(self.unreadable_ids))
        self.assertEqual({details for _, _, details in documents},
                         {'usage=document cause=legacy', 'usage=document cause=cle', 'usage=document cause=etiquette'})
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED').exists())
        ok = owner.get(self.document(self.healthy.pk), HTTP_ACCEPT='application/pdf')
        self.assertEqual((ok.status_code, b''.join(ok.streaming_content)), (200, PDF))

    def test_ECA02_C3_bidders_see_their_own_unreadable_submission_degraded(self):
        for user, context, submission in ((self.owner3, self.org3, self.missing_key),
                                          (self.owner4, self.org4, self.tampered),
                                          (self.provider_user, self.provider, self.legacy)):
            client = self.as_user(user, context)
            one = client.get(reverse('tender_my_submission', args=[self.tender.pk]))
            self.assertEqual(one.status_code, 200, one.content)
            body = one.json()
            self.assertEqual((body['amount'], body['currency'], body['note'], body['unreadable']),
                             (None, None, None, True))
            mine = client.get(reverse('tender_my_submissions'))
            self.assertEqual((mine.status_code, mine.json()['results'][0]['unreadable']), (200, True))
            download = client.get(self.document(submission.pk), HTTP_ACCEPT='application/pdf')
            self.assertEqual((download.status_code, download.json()['code']), (503, 'submission_unreadable'))
        own = self.failures('TENDER_DECRYPT_FAILED_OWN')
        self.assertEqual(len(own), 3)  # une par soumissionnaire, malgré deux lectures chacun
        healthy = self.as_user(self.bidder, self.bidder_org).get(reverse('tender_my_submissions'))
        self.assertEqual(healthy.json()['results'][0]['unreadable'], False)

    def test_ECA02_C3_putting_the_old_key_back_makes_the_row_readable_again(self):
        self.close()
        with override_settings(**BOTH_QA_ACTIVE):
            listing = self.as_user(self.owner).get(self.org_url('tender_org_submissions'))
            rows = {r['id']: r for r in listing.json()['results']}
        self.assertEqual((rows[str(self.missing_key.pk)]['unreadable'], rows[str(self.missing_key.pk)]['amount']),
                         (False, AMOUNT))


@override_settings(**QA)
class ECA02DownloadTests(RecetteBase):
    """C4 : téléchargement, négociation de contenu et en-têtes."""

    def test_ECA02_C4_pdf_with_private_headers_for_every_accept_header(self):
        sub_id = self.submit().json()['id']
        reference = TenderSubmission.objects.get().receipt_reference
        bidder = self.as_user(self.bidder, self.bidder_org)
        for accept in ('application/pdf', 'application/pdf, application/json', 'application/json', '*/*', 'text/html'):
            response = bidder.get(self.document(sub_id), HTTP_ACCEPT=accept)
            self.assertEqual(response.status_code, 200, accept)
            self.assertEqual(response['Content-Type'], 'application/pdf')
            self.assertEqual(response['Cache-Control'], 'private, no-store')
            self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(response['X-Accel-Buffering'], 'no')
            self.assertEqual(response['Content-Disposition'], f'attachment; filename="{reference}.pdf"')
            self.assertEqual(b''.join(response.streaming_content), PDF)
        response = bidder.get(self.document(sub_id))  # sans en-tête Accept
        self.assertEqual((response.status_code, response['Content-Type']), (200, 'application/pdf'))

    def test_ECA02_C4_errors_are_json_and_never_406(self):
        sub_id = self.submit().json()['id']
        cases = {
            'anonyme': (APIClient(), self.document(sub_id), 401, 'not_authenticated'),
            'inconnue': (self.as_user(self.bidder, self.bidder_org), self.document(uuid.uuid4()), 404,
                         'submission_not_found'),
            'étranger': (self.as_user(self.stranger), self.document(sub_id), 404, 'submission_not_found'),
            'scellée': (self.as_user(self.owner), self.document(sub_id), 403, 'submissions_sealed'),
        }
        for accept in ('application/pdf', 'application/pdf, application/json'):
            for label, (client, url, expected, code) in cases.items():
                response = client.get(url, HTTP_ACCEPT=accept)
                self.assertEqual((response.status_code, response['Content-Type']), (expected, 'application/json'),
                                 (label, accept))
                self.assertEqual(response.json()['code'], code, (label, accept))
                self.assertNotIn(AMOUNT, response.content.decode())
        TenderSubmission.objects.update(key_version='retiree')
        for accept in ('application/pdf', 'application/pdf, application/json'):
            response = self.as_user(self.bidder, self.bidder_org).get(self.document(sub_id), HTTP_ACCEPT=accept)
            self.assertEqual((response.status_code, response['Content-Type'], response.json()['code']),
                             (503, 'application/json', 'submission_unreadable'))


@override_settings(**QA)
class ECA02CommandTests(RecetteBase):
    """C5 : `rotate_tender_keys` (`--report`, simple, `--full`) idempotente, journalisée, sans contenu."""

    def rotate(self, *args):
        out, err = io.StringIO(), io.StringIO()
        call_command('rotate_tender_keys', *args, stdout=out, stderr=err)
        return out.getvalue() + err.getvalue()

    def test_ECA02_C5_simple_rotation_report_idempotence_and_audit(self):
        with override_settings(**OLD_ACTIVE):
            self.submit()
            self.submit(self.provider_user, self.provider)
        org3, owner3 = self.organization('Soumissionnaire Trois', 'b3@example.com')
        self.submit(owner3, org3)  # sous « qa »
        outputs = []
        with override_settings(**BOTH_QA_ACTIVE), capture_every_log() as logs:
            report = self.rotate('--report')
            outputs.append(report)
            self.assertIn('Version active : qa', report)
            self.assertIn('old : 2', report.splitlines())
            self.assertIn('qa : 1', report.splitlines())
            self.assertIn('Fichiers bids/ non référencés : ', report)
            outputs.append(self.rotate('--dry-run'))
            self.assertEqual(TenderSubmission.objects.filter(key_version='old').count(), 2)
            first = self.rotate('--batch', '1')
            outputs.append(first)
            self.assertIn('réenveloppées : 2', first)
            second = self.rotate()
            outputs.append(second)
            self.assertIn('réenveloppées : 0', second)
            final = self.rotate('--report')
            outputs.append(final)
            self.assertNotIn('old : ', final)
            self.assertIn('qa : 3', final.splitlines())
        self.assertEqual(list(AuditLog.objects.filter(action='TENDER_KEYS_ROTATED').values_list('actor', 'details')),
                         [(None, 'de=old vers=qa nombre=2')])
        with override_settings(**QA):  # ancienne clé retirée : tout reste lisible
            self.close()
            rows = self.as_user(self.owner).get(self.org_url('tender_org_submissions')).json()['results']
            self.assertEqual([r['unreadable'] for r in rows], [False] * 3)
        for text in outputs + logs:
            for secret in (AMOUNT, NOTE, KEY_QA, KEY_OLD):
                self.assertNotIn(secret, text)

    def test_ECA02_C5_full_rotation_rewrites_everything_and_is_safe_to_rerun(self):
        with override_settings(**OLD_ACTIVE):
            with self.captureOnCommitCallbacks(execute=True):
                self.submit()
                self.submit(self.provider_user, self.provider)
        before = {s.pk: (s.wrapped_dek, s.payload_enc, s.document.name) for s in TenderSubmission.objects.all()}
        with override_settings(**BOTH_QA_ACTIVE), capture_every_log() as logs:
            with self.captureOnCommitCallbacks(execute=True):
                first = self.rotate('--full', '--batch', '1')
            self.assertIn('réenveloppées : 2', first)
            report = self.rotate('--report')
            self.assertIn('qa : 2', report.splitlines())
            listed = {line.strip() for line in report.splitlines() if line.startswith('  ')}
            current = {s.document.name for s in TenderSubmission.objects.all()}
            self.assertFalse(listed & (current | {name for _, _, name in before.values()}))
            with self.captureOnCommitCallbacks(execute=True):
                again = self.rotate('--full')
            self.assertIn('en erreur : 0', again)
        for submission in TenderSubmission.objects.all():
            self.assertEqual(submission.key_version, 'qa')
            old_dek, old_payload, old_name = before[submission.pk]
            self.assertNotEqual((submission.wrapped_dek, submission.payload_enc), (old_dek, old_payload))
            self.assertFalse(submission.document.storage.exists(old_name))
        with override_settings(**QA):
            self.close()
            listing = self.as_user(self.owner).get(self.org_url('tender_org_submissions')).json()['results']
            self.assertEqual({(r['amount'], r['note'], r['unreadable']) for r in listing}, {(AMOUNT, NOTE, False)})
            for submission in TenderSubmission.objects.all():
                self.assertEqual(services.open_document(submission), PDF)
        details = list(AuditLog.objects.filter(action='TENDER_KEYS_ROTATED').values_list('details', flat=True))
        self.assertEqual(sorted(details), ['complète vers=qa nombre=2'] * 2)
        for text in [first, again, report] + logs:
            for secret in (AMOUNT, NOTE, KEY_QA, KEY_OLD):
                self.assertNotIn(secret, text)

    def test_ECA02_C5_a_row_whose_key_was_removed_is_reported_without_content(self):
        with override_settings(**OLD_ACTIVE):
            self.submit()
        sub_id = str(TenderSubmission.objects.get().pk)
        with capture_every_log() as logs, self.assertRaises(CommandError) as caught:
            self.rotate()
        self.assertIn(sub_id, str(caught.exception))
        for text in [str(caught.exception)] + logs:
            for secret in (AMOUNT, NOTE, KEY_QA, KEY_OLD):
                self.assertNotIn(secret, text)
        self.assertFalse(AuditLog.objects.filter(action='TENDER_KEYS_ROTATED').exists())

    def interrupt_on_second_call(self, target, attribute):
        """Simule un Ctrl+C (KeyboardInterrupt) au 2e appel de `target.attribute`."""
        real, calls = getattr(target, attribute), []

        def wrapper(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(*args, **kwargs)

        return mock.patch.object(target, attribute, side_effect=wrapper)

    def test_ECA02_C5_an_interrupted_rotation_is_still_audited_and_can_resume(self):
        from . import crypto, key_migration

        with override_settings(**OLD_ACTIVE):
            self.submit()
            self.submit(self.provider_user, self.provider)
        with override_settings(**BOTH_QA_ACTIVE):
            with self.interrupt_on_second_call(crypto, 'rewrap'), self.assertRaises(KeyboardInterrupt):
                self.rotate('--batch', '1')
            rotated = AuditLog.objects.filter(action='TENDER_KEYS_ROTATED').values_list('details', flat=True)
            self.assertEqual(list(rotated), ['de=old vers=qa nombre=1 interrompue=oui'])
            self.assertIn('réenveloppées : 1', self.rotate())  # reprise
            with self.interrupt_on_second_call(key_migration, 'save_durably'), self.assertRaises(KeyboardInterrupt):
                self.rotate('--full')
        details = sorted(AuditLog.objects.filter(action='TENDER_KEYS_ROTATED').values_list('details', flat=True))
        self.assertEqual(details, ['complète vers=qa nombre=1 interrompue=oui', 'de=old vers=qa nombre=1',
                                   'de=old vers=qa nombre=1 interrompue=oui'])
        with override_settings(**QA):  # tout reste lisible sous la seule clé active
            for submission in TenderSubmission.objects.all():
                self.assertEqual(services.read_submission_content(submission, 'own')['note'], NOTE)

    def test_ECA02_C5_reverse_is_refused_outside_dev_and_test_even_in_dry_run(self):
        for env in ('production', 'staging', ''):
            with override_settings(DJANGO_ENV=env, **QA):
                for args in (('--reverse', '--yes'), ('--reverse', '--yes', '--dry-run'), ('--reverse', '--dry-run')):
                    with self.assertRaises(CommandError, msg=(env, args)) as caught:
                        call_command('encrypt_tender_submissions', *args, stdout=io.StringIO())
                    self.assertIn('DJANGO_ENV=dev ou test', str(caught.exception))


class ECA02StartupCheckTests(SimpleTestCase):
    """C7 : contrôle `tenders.E001` en production."""

    def errors(self, keys, active='v1', **overrides):
        with override_settings(DJANGO_ENV='production', TENDER_ENCRYPTION_KEYS=keys, TENDER_ENCRYPTION_ACTIVE=active,
                               **overrides):
            return checks.check_tender_encryption_keys(None)

    def assertRefused(self, keys, *fragments, active='v1', **overrides):
        errors = self.errors(keys, active, **overrides)
        self.assertEqual([e.id for e in errors], ['tenders.E001'], keys)
        text = f'{errors[0].msg} {errors[0].hint}'
        for fragment in fragments:
            self.assertIn(fragment, text)
        for value in [keys] + [v for v in overrides.values() if isinstance(v, str)]:
            secret = value.split(':', 1)[-1]
            if len(secret) >= 16:
                self.assertNotIn(secret, text)  # aucune clé ni secret dans le message

    def test_ECA02_C7_absent_short_long_and_badly_encoded_keys(self):
        self.assertRefused('', 'absent')
        self.assertRefused(f'v1:{base64.b64encode(os.urandom(16)).decode()}', '32 octets')
        self.assertRefused(f'v1:{base64.b64encode(os.urandom(48)).decode()}', '32 octets')
        self.assertRefused('v1:pas_du_base64@@', 'base64')
        self.assertRefused(f'v1:{KEY_QA}', 'ne correspond', active='v2')
        self.assertRefused(f'v1:{KEY_QA}', 'explicitement', active='')

    def test_ECA02_C7_passphrase_and_duplicate_versions(self):
        passphrase = b'Gombe#Lingwala*Ngaliema7Bandal!Q'
        self.assertEqual(len(passphrase), 32)
        self.assertGreaterEqual(len(set(passphrase)), checks.MIN_DISTINCT_BYTES)  # refusée comme phrase de passe
        self.assertRefused(f'v1:{base64.b64encode(passphrase).decode()}', 'imprimables')
        self.assertRefused(f'v2:{KEY_QA},v1:{KEY_QA}', 'même clé', active='v2')

    def test_ECA02_C7_key_reused_from_another_secret(self):
        raw = os.urandom(32)
        b64, url = base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode().rstrip('=')
        self.assertRefused(f'v1:{b64}', 'reprend SECRET_KEY', SECRET_KEY=b64)
        self.assertRefused(f'v1:{b64}', 'reprend SECRET_KEY', SECRET_KEY=url)
        self.assertRefused(f'v1:{b64}', 'reprend SOCIAL_TOKEN_KEY', SOCIAL_TOKEN_KEY=b64)
        hashed = base64.b64encode(hashlib.sha256(b'secret-social-qa').digest()).decode()
        self.assertRefused(f'v1:{hashed}', 'reprend SOCIAL_TOKEN_KEY', SOCIAL_TOKEN_KEY='secret-social-qa')
        with mock.patch.dict(os.environ, {'EVENTS_TICKET_SECRET': b64}):  # lu dans l'environnement
            self.assertRefused(f'v1:{b64}', 'reprend EVENTS_TICKET_SECRET')
        ticket_hash = base64.b64encode(hashlib.sha256(b'ticket-qa').digest()).decode()
        with mock.patch.dict(os.environ, {'EVENTS_TICKET_SECRET': 'ticket-qa'}):
            self.assertRefused(f'v1:{ticket_hash}', 'reprend EVENTS_TICKET_SECRET')

    def test_ECA02_C7_a_proper_configuration_passes_and_dev_test_are_silent(self):
        with mock.patch.dict(os.environ, {'EVENTS_TICKET_SECRET': 'ticket-qa'}):
            self.assertEqual(self.errors(f'v2:{KEY_OLD},v1:{KEY_QA}', active='v2', SECRET_KEY='autre-secret',
                                         SOCIAL_TOKEN_KEY='autre-cle'), [])
        for env in ('dev', 'test'):
            with override_settings(DJANGO_ENV=env, TENDER_ENCRYPTION_KEYS=''):
                self.assertEqual(checks.check_tender_encryption_keys(None), [])


@override_settings(**QA)
class ECA02SensitiveDataTests(RecetteBase):
    """C8 et C9 : rapports d'erreur, journaux, audit et outbox sans contenu de soumission ; actions journalisées."""

    def test_ECA02_C8_error_report_masks_amount_currency_and_note_in_post_data(self):
        client = self.as_user(self.bidder, self.bidder_org)
        client.raise_request_exception = False
        with mock.patch.object(services, 'submit', side_effect=RuntimeError('panne simulée')), \
                self.assertLogs('django.request', level='ERROR') as logs:
            response = client.post(reverse('tender_submit', args=[self.tender.pk]), {
                'amount': AMOUNT, 'currency': 'CDF', 'note': NOTE, 'document': pdf(),
            }, format='multipart')
        self.assertEqual(response.status_code, 500)
        record = logs.records[0]
        request = record.request
        self.assertEqual(set(request.sensitive_post_parameters), {'amount', 'currency', 'note'})
        reporter = ExceptionReporter(request, *record.exc_info)
        post = reporter.filter.get_post_parameters(request)
        for field in ('amount', 'currency', 'note'):
            self.assertEqual(post[field], reporter.filter.cleansed_substitute)
        self.assertNotIn(AMOUNT, logs.output[0])
        self.assertNotIn(NOTE, logs.output[0])

    def test_ECA02_C9_journey_leaves_no_content_in_logs_audit_or_outbox_and_logs_sensitive_actions(self):
        with capture_every_log() as logs:
            sub_id = self.submit().json()['id']
            self.submit(amount='77.77', note=NOTE)  # remplacement
            bidder = self.as_user(self.bidder, self.bidder_org)
            bidder.get(self.document(sub_id))
            self.close()
            owner = self.as_user(self.owner)
            owner.get(self.org_url('tender_org_submissions'))
            owner.get(self.document(sub_id))
            TenderSubmission.objects.update(key_version='retiree')
            owner.get(self.org_url('tender_org_submissions'))
            owner.get(self.document(sub_id))
            bidder.get(reverse('tender_my_submissions'))
        actions = set(AuditLog.objects.values_list('action', flat=True))
        for expected in ('TENDER_SUBMISSION_RECEIVED', 'TENDER_SUBMISSION_REPLACED', 'TENDER_SUBMISSION_DOWNLOADED',
                         'TENDER_SUBMISSIONS_OPENED', 'TENDER_SUBMISSIONS_READ', 'TENDER_DECRYPT_FAILED_RECEIVED',
                         'TENDER_DECRYPT_FAILED_DOCUMENT', 'TENDER_DECRYPT_FAILED_OWN'):
            self.assertIn(expected, actions)
        self.assertEqual(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED').count(), 2)
        secrets_ = (AMOUNT, '77.77', NOTE, 'SENTINELLE', KEY_QA)
        for entry in AuditLog.objects.all():
            for secret in secrets_:
                self.assertNotIn(secret, f'{entry.details} {entry.target_type}')
        for event in OutboxEvent.objects.all():
            for secret in secrets_:
                self.assertNotIn(secret, json.dumps(event.payload, default=str))
        for line in logs:
            for secret in secrets_:
                self.assertNotIn(secret, line)

    def test_ECA02_C9_validation_errors_never_echo_amount_or_note(self):
        long_note = 'QA-SECRET ' * 300
        response = self.submit(note=long_note)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('QA-SECRET', response.content.decode())
        response = self.submit(amount='-5', note='QA-SECRET')
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('QA-SECRET', response.content.decode())
        self.assertNotIn('-5', response.content.decode())
        self.assertFalse(TenderSubmission.objects.exists())

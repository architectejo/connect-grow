"""Rechiffrement des soumissions existantes et rotation des clés (ECA-02, ADR 0013). Appelé par les commandes
`encrypt_tender_submissions` et `rotate_tender_keys`.

Les colonnes en clair `amount`, `currency` et `note` n'existent plus dans le modèle courant : tant qu'elles sont en base
(migration 0003 appliquée, 0004 non), on les lit et on les efface par le MODÈLE HISTORIQUE de l'état 0003 (ORM seul).
"""
import uuid
from decimal import Decimal

from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.moderation.services import record_audit

from . import crypto
from .models import TenderSubmission

LEGACY_STATE = ('tenders', '0003_submission_encryption_fields')
DROP_MIGRATION = ('tenders', '0004_drop_plaintext_bid_columns')


class MigrationToolError(Exception):
    pass


def _legacy_model():
    executor = MigrationExecutor(connection)
    if DROP_MIGRATION in executor.loader.applied_migrations:
        raise MigrationToolError(
            "Les colonnes en clair ont déjà été supprimées (migration 0004) : opération impossible."
        )
    return executor.loader.project_state([LEGACY_STATE]).apps.get_model('tenders', 'TenderSubmission')


def _storage():
    return TenderSubmission._meta.get_field('document').storage


def encrypt_existing(*, dry_run=False, batch=100) -> dict:
    """Chiffre les soumissions sans `wrapped_dek`. Idempotente. `{'encrypted', 'remaining', 'errors'}` ;
    `errors` : identifiants des lignes laissées intactes (fichier manquant, montant absent)."""
    pending = list(TenderSubmission.objects.filter(wrapped_dek='').order_by('created_at', 'id').values_list('pk', flat=True))
    result = {'encrypted': 0, 'remaining': len(pending), 'errors': []}
    if not pending:
        return result
    legacy = _legacy_model()
    storage = _storage()
    for start in range(0, len(pending), max(1, batch)):
        for pk in pending[start:start + max(1, batch)]:
            row = legacy.objects.filter(pk=pk).first()
            if row is None or row.amount is None or not row.document or not storage.exists(row.document.name):
                result['errors'].append(str(pk))
                continue
            if dry_run:
                continue
            new_name = f'bids/{uuid.uuid4().hex}.enc'
            old_name = row.document.name
            try:
                with transaction.atomic():
                    with storage.open(old_name, 'rb') as handle:
                        pdf_bytes = handle.read()
                    dek = crypto.new_dek()
                    bidder = crypto.bidder_label(row.bidder_context_type, row.bidder_context_id)
                    wrapped, version = crypto.wrap_dek(dek, pk)
                    payload = crypto.seal_payload(
                        dek, pk, row.tender_id, bidder, amount=row.amount, currency=row.currency, note=row.note,
                    )
                    storage.save(new_name, ContentFile(crypto.seal_file(dek, pk, row.tender_id, bidder, pdf_bytes)))
                    legacy.objects.filter(pk=pk).update(
                        payload_enc=payload, wrapped_dek=wrapped, key_version=version, document=new_name,
                        amount=None, currency='', note='',
                    )
                    transaction.on_commit(lambda name=old_name: storage.delete(name))
            except Exception:
                storage.delete(new_name)
                raise
            result['encrypted'] += 1
    result['remaining'] = len(pending) - (0 if dry_run else result['encrypted'])
    if result['encrypted']:
        record_audit(None, 'TENDER_SUBMISSIONS_ENCRYPTED', details=f"chiffrées={result['encrypted']}")
    return result


def decrypt_existing(*, dry_run=False) -> dict:
    """Retour arrière (développement) : rétablit les colonnes en clair et les PDF `.pdf` ; avant la migration 0004
    inverse. Réservé à la mise au point, refusé en production par la commande."""
    rows = list(TenderSubmission.objects.exclude(wrapped_dek='').order_by('created_at', 'id'))
    result = {'decrypted': 0, 'errors': []}
    if not rows:
        return result
    legacy = _legacy_model()
    storage = _storage()
    for submission in rows:
        try:
            dek = crypto.unwrap_dek(submission.wrapped_dek, submission.key_version, submission.pk)
            bidder = crypto.bidder_label(submission.bidder_context_type, submission.bidder_context_id)
            content = crypto.open_payload(dek, submission.pk, submission.tender_id, bidder, submission.payload_enc)
            with storage.open(submission.document.name, 'rb') as handle:
                pdf_bytes = crypto.open_file(dek, submission.pk, submission.tender_id, bidder, handle.read())
        except (crypto.DecryptionError, crypto.EncryptionConfigError, OSError):
            result['errors'].append(str(submission.pk))
            continue
        if dry_run:
            continue
        new_name = f'bids/{uuid.uuid4().hex}.pdf'
        old_name = submission.document.name
        try:
            with transaction.atomic():
                storage.save(new_name, ContentFile(pdf_bytes))
                legacy.objects.filter(pk=submission.pk).update(
                    amount=Decimal(content['amount']), currency=content['currency'], note=content['note'],
                    payload_enc='', wrapped_dek='', key_version='', document=new_name,
                )
                transaction.on_commit(lambda name=old_name: storage.delete(name))
        except Exception:
            storage.delete(new_name)
            raise
        result['decrypted'] += 1
    if result['decrypted']:
        record_audit(None, 'TENDER_SUBMISSIONS_DECRYPTED_REVERSE', details=f"déchiffrées={result['decrypted']}")
    return result


def rotation_report() -> dict:
    """Décompte des soumissions chiffrées par version de clé maître."""
    from django.db.models import Count

    rows = TenderSubmission.objects.exclude(wrapped_dek='').values('key_version').annotate(n=Count('id'))
    return {row['key_version']: row['n'] for row in rows}


def rotate_keys(*, dry_run=False, batch=200) -> dict:
    """Réenveloppe les clés de données sous la clé maître active. Les fichiers et blobs ne sont pas réécrits.
    Idempotente, reprenable. `{'active', 'rotated', 'pending', 'errors'}`."""
    active = crypto.active_key_version()
    queryset = TenderSubmission.objects.exclude(wrapped_dek='').exclude(key_version=active)
    pending = list(queryset.order_by('created_at', 'id').values_list('pk', flat=True))
    result = {'active': active, 'rotated': 0, 'pending': len(pending), 'errors': []}
    if dry_run:
        return result
    sources = {}
    for start in range(0, len(pending), max(1, batch)):
        for submission in TenderSubmission.objects.filter(pk__in=pending[start:start + max(1, batch)]):
            try:
                wrapped, version = crypto.rewrap(
                    submission.wrapped_dek, submission.key_version, submission.pk, active,
                )
            except crypto.DecryptionError:
                result['errors'].append(str(submission.pk))
                continue
            with transaction.atomic():
                updated = TenderSubmission.objects.filter(
                    pk=submission.pk, key_version=submission.key_version,
                ).update(wrapped_dek=wrapped, key_version=version)
            if updated:
                result['rotated'] += 1
                sources[submission.key_version] = sources.get(submission.key_version, 0) + 1
    if result['rotated']:
        for source, count in sorted(sources.items()):
            record_audit(None, 'TENDER_KEYS_ROTATED', details=f'de={source} vers={active} nombre={count}')
    result['pending'] = len(pending) - result['rotated']
    return result


def rotate_full(*, dry_run=False, batch=100) -> dict:
    """Rotation COMPLÈTE (compromission d'une ancienne clé maître) : nouvelle clé de données par soumission, blob ET
    fichier réécrits sous la clé active. La rotation simple (`rotate_keys`) ne change que l'enveloppe : si l'ancienne
    KEK a fuité avec une copie des données, la DEK qu'elle protège reste valable ; ici elle est remplacée. Traite toutes
    les soumissions chiffrées, quelle que soit leur version. Reprenable (un échec laisse la ligne intacte)."""
    storage = _storage()
    active = crypto.active_key_version()
    pks = list(TenderSubmission.objects.exclude(wrapped_dek='').order_by('created_at', 'id').values_list('pk', flat=True))
    result = {'active': active, 'rotated': 0, 'pending': len(pks), 'errors': []}
    if dry_run:
        return result
    for pk in pks:
        submission = TenderSubmission.objects.filter(pk=pk).exclude(wrapped_dek='').first()
        if submission is None:
            continue
        bidder = crypto.bidder_label(submission.bidder_context_type, submission.bidder_context_id)
        old_name = submission.document.name
        new_name = f'bids/{uuid.uuid4().hex}.enc'
        try:
            old_dek = crypto.unwrap_dek(submission.wrapped_dek, submission.key_version, pk)
            content = crypto.open_payload(old_dek, pk, submission.tender_id, bidder, submission.payload_enc)
            with storage.open(old_name, 'rb') as handle:
                pdf_bytes = crypto.open_file(old_dek, pk, submission.tender_id, bidder, handle.read())
        except (crypto.DecryptionError, crypto.EncryptionConfigError, OSError):
            result['errors'].append(str(pk))
            continue
        dek = crypto.new_dek()
        wrapped, version = crypto.wrap_dek(dek, pk)
        payload = crypto.seal_payload(
            dek, pk, submission.tender_id, bidder,
            amount=content['amount'], currency=content['currency'], note=content['note'],
        )
        try:
            with transaction.atomic():
                storage.save(new_name, ContentFile(crypto.seal_file(dek, pk, submission.tender_id, bidder, pdf_bytes)))
                updated = TenderSubmission.objects.filter(pk=pk, wrapped_dek=submission.wrapped_dek).update(
                    payload_enc=payload, wrapped_dek=wrapped, key_version=version, document=new_name,
                )
                if not updated:  # modifiée entre-temps (dépôt remplacé) : on laisse la ligne telle quelle
                    storage.delete(new_name)
                    continue
                transaction.on_commit(lambda name=old_name: storage.delete(name))
        except Exception:
            storage.delete(new_name)
            raise
        result['rotated'] += 1
    result['pending'] = len(pks) - result['rotated']
    if result['rotated']:
        record_audit(None, 'TENDER_KEYS_ROTATED', details=f"complète vers={active} nombre={result['rotated']}")
    return result

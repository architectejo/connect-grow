"""Rechiffrement des soumissions existantes et rotation des clés (ECA-02, ADR 0013). Appelé par les commandes
`encrypt_tender_submissions` et `rotate_tender_keys`.

Les colonnes en clair `amount`, `currency` et `note` n'existent plus dans le modèle courant : tant qu'elles sont en base
(migration 0003 appliquée, 0004 non), on les lit et on les efface par le MODÈLE HISTORIQUE de l'état 0003 (ORM seul).

Écriture d'un fichier (commun aux trois traitements de masse) : nouveau fichier écrit, forcé sur disque et relu
(`files.save_durably`, nom renvoyé par le stockage), puis ligne mise à jour dans une transaction ; l'ancien fichier
n'est effacé qu'après validation, en mode robuste (`files.delete_after_commit`). Le bloc `except` qui efface le nouveau
fichier ne couvre donc que les échecs AVANT validation : il ne peut jamais effacer un fichier déjà référencé.

Journal : l'entrée d'audit d'un traitement de masse est écrite dans un `finally` dès qu'au moins une ligne a été
traitée, même si une erreur interrompt la commande (détail `interrompue=oui`).
"""
import logging
import uuid
from decimal import Decimal

from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count

from apps.moderation.services import record_audit

from . import crypto
from .files import delete_after_commit, save_durably
from .models import TenderSubmission

LEGACY_STATE = ('tenders', '0003_submission_encryption_fields')
DROP_MIGRATION = ('tenders', '0004_drop_plaintext_bid_columns')
BIDS_DIRECTORY = 'bids'

logger = logging.getLogger(__name__)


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


def _max_name_length():
    return TenderSubmission._meta.get_field('document').max_length


def _batches(items, size):
    size = max(1, size or 1)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _audit_mass_operation(action, details, interrupted):
    """Écrit l'entrée d'audit d'un traitement de masse (appelé dans un `finally`). Si le traitement a été interrompu par
    une erreur, un échec de l'audit est journalisé sans remplacer cette erreur d'origine ; sinon il remonte (la
    commande échoue : une action sensible ne reste pas sans trace silencieusement). `details` : décomptes et versions
    seulement, aucun contenu."""
    details += ' interrompue=oui' if interrupted else ''
    try:
        record_audit(None, action, details=details)
    except Exception:
        logger.exception("Échec de l'écriture de l'audit %s (%s).", action, details)
        if not interrupted:
            raise


def encrypt_existing(*, dry_run=False, batch=100) -> dict:
    """Chiffre les soumissions sans `wrapped_dek`. Idempotente. `{'encrypted', 'remaining', 'errors'}` ;
    `errors` : identifiants des lignes laissées intactes (fichier manquant, montant absent)."""
    pending = list(TenderSubmission.objects.filter(wrapped_dek='').order_by('created_at', 'id').values_list('pk', flat=True))
    result = {'encrypted': 0, 'remaining': len(pending), 'errors': []}
    if not pending:
        return result
    legacy = _legacy_model()
    storage = _storage()
    interrupted = True
    try:
        for chunk in _batches(pending, batch):
            rows = {row.pk: row for row in legacy.objects.filter(pk__in=chunk)}
            for pk in chunk:
                row = rows.get(pk)
                if row is None or row.amount is None or not row.document or not storage.exists(row.document.name):
                    result['errors'].append(str(pk))
                    continue
                if dry_run:
                    continue
                if _encrypt_legacy_row(legacy, storage, row):
                    result['encrypted'] += 1
        interrupted = False
    finally:
        if result['encrypted']:
            _audit_mass_operation('TENDER_SUBMISSIONS_ENCRYPTED', f"chiffrées={result['encrypted']}", interrupted)
    result['remaining'] = len(pending) - (0 if dry_run else result['encrypted'])
    return result


def _encrypt_legacy_row(legacy, storage, row) -> bool:
    pk, old_name = row.pk, row.document.name
    with storage.open(old_name, 'rb') as handle:
        pdf_bytes = handle.read()
    dek = crypto.new_dek()
    bidder = crypto.bidder_label(row.bidder_context_type, row.bidder_context_id)
    wrapped, version = crypto.wrap_dek(dek, pk)
    payload = crypto.seal_payload(dek, pk, row.tender_id, bidder, amount=row.amount, currency=row.currency, note=row.note)
    saved = save_durably(
        storage, f'{BIDS_DIRECTORY}/{uuid.uuid4().hex}.enc', crypto.seal_file(dek, pk, row.tender_id, bidder, pdf_bytes),
        max_length=_max_name_length(),
    )
    try:
        with transaction.atomic():
            updated = legacy.objects.filter(pk=pk, wrapped_dek='').update(
                payload_enc=payload, wrapped_dek=wrapped, key_version=version, document=saved,
                amount=None, currency='', note='',
            )
            if updated:
                delete_after_commit(storage, old_name)
    except Exception:
        storage.delete(saved)  # la ligne n'a pas été validée : le nouveau fichier n'est référencé par personne
        raise
    if not updated:  # chiffrée entre-temps (dépôt remplacé, autre exécution) : rien à faire
        storage.delete(saved)
    return bool(updated)


def decrypt_existing(*, dry_run=False) -> dict:
    """Retour arrière (développement) : rétablit les colonnes en clair et les PDF `.pdf` ; avant la migration 0004
    inverse. Réservé à la mise au point, refusé en production par la commande."""
    rows = list(TenderSubmission.objects.exclude(wrapped_dek='').order_by('created_at', 'id'))
    result = {'decrypted': 0, 'errors': []}
    if not rows:
        return result
    legacy = _legacy_model()
    storage = _storage()
    interrupted = True
    try:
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
            old_name = submission.document.name
            saved = save_durably(
                storage, f'{BIDS_DIRECTORY}/{uuid.uuid4().hex}.pdf', pdf_bytes, max_length=_max_name_length(),
            )
            try:
                with transaction.atomic():
                    updated = legacy.objects.filter(pk=submission.pk, wrapped_dek=submission.wrapped_dek).update(
                        amount=Decimal(content['amount']), currency=content['currency'], note=content['note'],
                        payload_enc='', wrapped_dek='', key_version='', document=saved,
                    )
                    if updated:
                        delete_after_commit(storage, old_name)
            except Exception:
                storage.delete(saved)
                raise
            if not updated:
                storage.delete(saved)
                continue
            result['decrypted'] += 1
        interrupted = False
    finally:
        if result['decrypted']:
            _audit_mass_operation('TENDER_SUBMISSIONS_DECRYPTED_REVERSE', f"déchiffrées={result['decrypted']}", interrupted)
    return result


def rotation_report() -> dict:
    """Décompte des soumissions chiffrées par version de clé maître."""
    rows = TenderSubmission.objects.exclude(wrapped_dek='').values('key_version').annotate(n=Count('id'))
    return {row['key_version']: row['n'] for row in rows}


def orphan_files() -> list:
    """Fichiers de `bids/` qu'aucune soumission ne référence (ancien fichier dont la suppression après validation a
    échoué, reste d'une exécution interrompue). Triés par nom. À lancer application arrêtée avant de supprimer : un dépôt
    en cours d'enregistrement a brièvement un fichier écrit avant sa ligne."""
    storage = _storage()
    if not storage.exists(BIDS_DIRECTORY):
        return []
    on_disk = {f'{BIDS_DIRECTORY}/{name}' for name in storage.listdir(BIDS_DIRECTORY)[1]}
    referenced = set(TenderSubmission.objects.exclude(document='').values_list('document', flat=True))
    return sorted(on_disk - referenced)


def rotate_keys(*, dry_run=False, batch=200) -> dict:
    """Réenveloppe les clés de données sous la clé maître active. Les fichiers et blobs ne sont pas réécrits.
    Idempotente, reprenable. `{'active', 'rotated', 'pending', 'skipped', 'errors'}`."""
    active = crypto.active_key_version()
    queryset = TenderSubmission.objects.exclude(wrapped_dek='').exclude(key_version=active)
    pending = list(queryset.order_by('created_at', 'id').values_list('pk', flat=True))
    result = {'active': active, 'rotated': 0, 'pending': len(pending), 'skipped': 0, 'errors': []}
    if dry_run:
        return result
    sources = {}
    interrupted = True
    try:
        for chunk in _batches(pending, batch):
            for submission in TenderSubmission.objects.filter(pk__in=chunk):
                try:
                    wrapped, version = crypto.rewrap(
                        submission.wrapped_dek, submission.key_version, submission.pk, active,
                    )
                except crypto.DecryptionError:
                    result['errors'].append(str(submission.pk))
                    continue
                with transaction.atomic():
                    updated = TenderSubmission.objects.filter(
                        pk=submission.pk, wrapped_dek=submission.wrapped_dek, key_version=submission.key_version,
                    ).update(wrapped_dek=wrapped, key_version=version)
                if updated:
                    result['rotated'] += 1
                    sources[submission.key_version] = sources.get(submission.key_version, 0) + 1
                else:
                    result['skipped'] += 1
        interrupted = False
    finally:
        for source, count in sorted(sources.items()):
            _audit_mass_operation('TENDER_KEYS_ROTATED', f'de={source} vers={active} nombre={count}', interrupted)
    result['pending'] = len(pending) - result['rotated'] - result['skipped']
    return result


def rotate_full(*, dry_run=False, batch=100) -> dict:
    """Rotation COMPLÈTE (compromission d'une ancienne clé maître) : nouvelle clé de données par soumission, blob ET
    fichier réécrits sous la clé active. La rotation simple (`rotate_keys`) ne change que l'enveloppe : si l'ancienne
    KEK a fuité avec une copie des données, la DEK qu'elle protège reste valable ; ici elle est remplacée. Traite toutes
    les soumissions chiffrées, quelle que soit leur version, par lots de `batch`. Un échec laisse la ligne intacte.

    `skipped` : lignes modifiées entre la lecture et la mise à jour (dépôt remplacé pendant la rotation : le nouveau
    dépôt a déjà sa propre clé de données) ; elles ne sont pas touchées."""
    storage = _storage()
    active = crypto.active_key_version()
    pks = list(TenderSubmission.objects.exclude(wrapped_dek='').order_by('created_at', 'id').values_list('pk', flat=True))
    result = {'active': active, 'rotated': 0, 'pending': len(pks), 'skipped': 0, 'errors': []}
    if dry_run:
        return result
    interrupted = True
    try:
        for chunk in _batches(pks, batch):
            for submission in TenderSubmission.objects.filter(pk__in=chunk).exclude(wrapped_dek='').order_by('created_at', 'id'):
                outcome = _rotate_one(storage, submission)
                if outcome == 'error':
                    result['errors'].append(str(submission.pk))
                else:
                    result[outcome] += 1
        interrupted = False
    finally:
        if result['rotated']:
            _audit_mass_operation('TENDER_KEYS_ROTATED', f"complète vers={active} nombre={result['rotated']}", interrupted)
    result['pending'] = len(pks) - result['rotated'] - result['skipped']
    return result


def _changed_since_read(submission) -> bool:
    return not TenderSubmission.objects.filter(
        pk=submission.pk, wrapped_dek=submission.wrapped_dek, document=submission.document.name,
    ).exists()


def _rotate_one(storage, submission) -> str:
    """`'rotated'`, `'skipped'` (ligne modifiée entre-temps) ou `'error'` (illisible : laissée intacte)."""
    pk = submission.pk
    bidder = crypto.bidder_label(submission.bidder_context_type, submission.bidder_context_id)
    old_name = submission.document.name
    try:
        old_dek = crypto.unwrap_dek(submission.wrapped_dek, submission.key_version, pk)
        content = crypto.open_payload(old_dek, pk, submission.tender_id, bidder, submission.payload_enc)
        with storage.open(old_name, 'rb') as handle:
            pdf_bytes = crypto.open_file(old_dek, pk, submission.tender_id, bidder, handle.read())
    except (crypto.DecryptionError, crypto.EncryptionConfigError, OSError):
        if _changed_since_read(submission):  # remplacée entre-temps (ancien fichier déjà effacé par le dépôt)
            return 'skipped'
        return 'error'
    dek = crypto.new_dek()
    wrapped, version = crypto.wrap_dek(dek, pk)
    payload = crypto.seal_payload(
        dek, pk, submission.tender_id, bidder,
        amount=content['amount'], currency=content['currency'], note=content['note'],
    )
    saved = save_durably(
        storage, f'{BIDS_DIRECTORY}/{uuid.uuid4().hex}.enc', crypto.seal_file(dek, pk, submission.tender_id, bidder, pdf_bytes),
        max_length=_max_name_length(),
    )
    try:
        with transaction.atomic():
            updated = TenderSubmission.objects.filter(
                pk=pk, wrapped_dek=submission.wrapped_dek, document=old_name,
            ).update(payload_enc=payload, wrapped_dek=wrapped, key_version=version, document=saved)
            if updated:
                delete_after_commit(storage, old_name)
    except Exception:
        storage.delete(saved)  # la ligne n'a pas été validée : le nouveau fichier n'est référencé par personne
        raise
    if not updated:  # dépôt remplacé pendant la rotation : la ligne et ses fichiers restent tels quels
        storage.delete(saved)
        return 'skipped'
    return 'rotated'

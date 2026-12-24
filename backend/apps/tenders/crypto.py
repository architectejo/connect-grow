"""Chiffrement au repos des soumissions d'appels d'offres (ADR 0013).

AES-256-GCM par enveloppe : une clé de données (DEK) aléatoire par soumission chiffre le contenu (blob JSON et PDF) ;
la DEK est enveloppée par une clé maître versionnée (KEK) issue de l'environnement (`TENDER_ENCRYPTION_KEYS`).
Les données associées (AAD) lient chaque chiffré à l'identifiant de la soumission, à celui de l'appel, au contexte
soumissionnaire (type:id) et au champ :
un chiffré recopié sur une autre ligne échoue au déchiffrement.

Format d'un chiffré : 0x01 (version du format) | nonce (12 octets) | texte chiffré | étiquette GCM (16 octets).
Ce module ne dépend pas de l'ORM. Aucun message d'erreur ne contient de clé ni de donnée en clair.
"""
import base64
import binascii
import json
import os
import re
import uuid
from decimal import Decimal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

FORMAT_VERSION = b'\x01'
NONCE_SIZE = 12
KEY_SIZE = 32
FIELD_PAYLOAD = 'payload'
FIELD_DOCUMENT = 'document'
DEV_KEY_VERSION = 'dev'
_VERSION_RE = re.compile(r'^[A-Za-z0-9_-]{1,20}$')


class EncryptionConfigError(Exception):
    """Réglages de clés absents ou mal formés (message sans valeur de clé)."""


class DecryptionError(Exception):
    """Déchiffrement impossible : clé inconnue, chiffré altéré ou lié à un autre contexte."""


def _is_dev_like() -> bool:
    return getattr(settings, 'DJANGO_ENV', 'production') in ('dev', 'test')


def parse_keys(raw: str) -> dict:
    """`v2:<base64>,v1:<base64>` -> `{version: clé de 32 octets}` (l'ordre est conservé)."""
    keys = {}
    for item in (raw or '').split(','):
        item = item.strip()
        if not item:
            continue
        version, separator, encoded = item.partition(':')
        if not separator or not _VERSION_RE.match(version):
            raise EncryptionConfigError("Une entrée de TENDER_ENCRYPTION_KEYS n'a pas le format « version:clé ».")
        if version in keys:
            raise EncryptionConfigError(f"La version de clé « {version} » est déclarée deux fois.")
        try:
            key = base64.b64decode(encoded.strip(), validate=True)
        except (binascii.Error, ValueError):
            raise EncryptionConfigError(f"La clé « {version} » n'est pas en base64.") from None
        if len(key) != KEY_SIZE:
            raise EncryptionConfigError(f"La clé « {version} » doit faire exactement {KEY_SIZE} octets.")
        keys[version] = key
    return keys


def keyring() -> tuple:
    """`(clés par version, version active)`. En dev et test sans réglage : clé dérivée de SECRET_KEY (HKDF)."""
    raw = getattr(settings, 'TENDER_ENCRYPTION_KEYS', '') or ''
    keys = parse_keys(raw)
    if not keys:
        if not _is_dev_like():
            raise EncryptionConfigError("TENDER_ENCRYPTION_KEYS est absent.")
        derived = HKDF(
            algorithm=hashes.SHA256(), length=KEY_SIZE, salt=None, info=b'tenders-dev',
        ).derive(settings.SECRET_KEY.encode('utf-8'))
        return {DEV_KEY_VERSION: derived}, DEV_KEY_VERSION
    active = (getattr(settings, 'TENDER_ENCRYPTION_ACTIVE', '') or '').strip()
    if not active:
        if not _is_dev_like():
            raise EncryptionConfigError("TENDER_ENCRYPTION_ACTIVE doit être défini explicitement en production.")
        active = next(iter(keys))
    if active not in keys:
        raise EncryptionConfigError("TENDER_ENCRYPTION_ACTIVE ne correspond à aucune clé déclarée.")
    return keys, active


def active_key_version() -> str:
    return keyring()[1]


def _kek(version: str) -> bytes:
    keys, _ = keyring()
    try:
        return keys[version]
    except KeyError:
        raise DecryptionError("Version de clé inconnue.") from None


def _seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_SIZE)
    return FORMAT_VERSION + nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def _open(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) < 1 + NONCE_SIZE + 16 or blob[:1] != FORMAT_VERSION:
        raise DecryptionError("Format de chiffré inconnu.")
    try:
        return AESGCM(key).decrypt(blob[1:1 + NONCE_SIZE], blob[1 + NONCE_SIZE:], aad)
    except InvalidTag:
        raise DecryptionError("Chiffré invalide ou altéré.") from None


def _uuid_text(value) -> str:
    """Forme canonique d'un identifiant (minuscules, tirets) : une AAD ne doit pas dépendre de la façon dont l'appelant
    a obtenu l'identifiant (objet UUID, chaîne en majuscules, sans tirets)."""
    return str(uuid.UUID(str(value)))


def _aad(submission_id, tender_id, bidder: str, field: str) -> bytes:
    """`bidder` : `TYPE:id` du contexte soumissionnaire (`bidder_label`)."""
    return f'{_uuid_text(submission_id)}|{_uuid_text(tender_id)}|{bidder}|{field}'.encode('ascii')


def bidder_label(context_type, context_id) -> str:
    return f'{context_type}:{_uuid_text(context_id)}'


def _dek_aad(submission_id) -> bytes:
    return b'dek|' + _uuid_text(submission_id).encode('ascii')


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode('ascii')


def _unb64(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text.encode('ascii'))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise DecryptionError("Chiffré mal encodé.") from None


def new_dek() -> bytes:
    return os.urandom(KEY_SIZE)


def wrap_dek(dek: bytes, submission_id, version: str = None) -> tuple:
    """`(DEK enveloppée en texte, version de clé utilisée)`."""
    version = version or active_key_version()
    return _b64(_seal(_kek(version), dek, _dek_aad(submission_id))), version


def unwrap_dek(wrapped: str, version: str, submission_id) -> bytes:
    return _open(_kek(version), _unb64(wrapped), _dek_aad(submission_id))


def rewrap(wrapped: str, from_version: str, submission_id, to_version: str = None) -> tuple:
    """Réenveloppe la DEK sous une autre version de KEK. Le contenu chiffré n'est pas touché."""
    return wrap_dek(unwrap_dek(wrapped, from_version, submission_id), submission_id, to_version)


def seal_payload(dek: bytes, submission_id, tender_id, bidder, *, amount: Decimal, currency: str, note: str) -> str:
    body = json.dumps({'amount': f'{Decimal(amount):.2f}', 'currency': currency, 'note': note}, ensure_ascii=False)
    return _b64(_seal(dek, body.encode('utf-8'), _aad(submission_id, tender_id, bidder, FIELD_PAYLOAD)))


def open_payload(dek: bytes, submission_id, tender_id, bidder, blob: str) -> dict:
    raw = _open(dek, _unb64(blob), _aad(submission_id, tender_id, bidder, FIELD_PAYLOAD))
    try:
        data = json.loads(raw.decode('utf-8'))
        return {'amount': Decimal(data['amount']), 'currency': data['currency'], 'note': data['note']}
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise DecryptionError("Contenu illisible.") from None


def seal_file(dek: bytes, submission_id, tender_id, bidder, content: bytes) -> bytes:
    return _seal(dek, content, _aad(submission_id, tender_id, bidder, FIELD_DOCUMENT))


def open_file(dek: bytes, submission_id, tender_id, bidder, blob: bytes) -> bytes:
    return _open(dek, blob, _aad(submission_id, tender_id, bidder, FIELD_DOCUMENT))

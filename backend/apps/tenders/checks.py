"""Contrôle de démarrage : clés de chiffrement des soumissions obligatoires hors développement et test (ADR 0013).

Refusé : clé absente ou mal formée, version active implicite ou inconnue, clé à faible entropie (moins de
`MIN_DISTINCT_BYTES` octets distincts), clé dont les 32 octets sont tous des caractères ASCII imprimables (phrase de
passe ou texte copié, pas des octets aléatoires), deux versions aux mêmes octets, clé reprise d'un autre secret
(`SECRET_KEY`, `SOCIAL_TOKEN_KEY`, `EVENTS_TICKET_SECRET` : valeur brute, valeur décodée en base64 standard ou URL, ou
leur SHA-256). Aucun message ne contient de clé.
"""
import base64
import binascii
import hashlib
import os

from django.conf import settings
from django.core.checks import Error, register

from . import crypto

MIN_DISTINCT_BYTES = 20  # 32 octets aléatoires en ont environ 30 ; moins de 20 n'arrive pas par hasard
PRINTABLE_ASCII = range(0x20, 0x7F)
FORBIDDEN_SETTINGS = ('SECRET_KEY', 'SOCIAL_TOKEN_KEY', 'EVENTS_TICKET_SECRET')


def _setting(name) -> str:
    value = getattr(settings, name, '') or ''
    if not value and name == 'EVENTS_TICKET_SECRET':  # lu aussi dans l'environnement (apps/events/tokens.py)
        value = os.environ.get(name, '')
    return value


def _b64_variants(text: str):
    """Octets décodés de `text` en base64 standard et URL (remplissage `=` ajouté si absent)."""
    compact = text.strip()
    padded = compact + '=' * (-len(compact) % 4)
    for altchars in (None, b'-_'):
        try:
            yield base64.b64decode(padded, altchars=altchars, validate=True)
        except (binascii.Error, ValueError):
            continue


def derived_forms(value: str) -> set:
    """Formes d'un secret qu'une clé de chiffrement ne doit pas reprendre."""
    raw = value.encode('utf-8')
    forms = {raw, hashlib.sha256(raw).digest()}
    for decoded in _b64_variants(value):
        forms.update({decoded, hashlib.sha256(decoded).digest()})
    return forms


def _error(message, hint):
    return Error(f"Chiffrement des soumissions d'appels d'offres : {message}", hint=hint, id='tenders.E001')


@register()
def check_tender_encryption_keys(app_configs, **kwargs):
    if getattr(settings, 'DJANGO_ENV', 'production') in ('dev', 'test'):
        return []
    hint = (
        "Définir TENDER_ENCRYPTION_KEYS (« v1:<base64 de 32 octets aléatoires> », générés par os.urandom) et "
        "TENDER_ENCRYPTION_ACTIVE, distincts de SECRET_KEY, SOCIAL_TOKEN_KEY et EVENTS_TICKET_SECRET."
    )
    try:
        keys, _ = crypto.keyring()
    except crypto.EncryptionConfigError as exc:
        return [_error(str(exc), hint)]
    seen = {}
    for version, key in keys.items():
        if key in seen:
            return [_error(f"les versions « {seen[key]} » et « {version} » ont la même clé.", hint)]
        seen[key] = version
        if len(set(key)) < MIN_DISTINCT_BYTES:
            return [_error(f"la clé « {version} » a une entropie trop faible (octets répétés, zéros).", hint)]
        if all(byte in PRINTABLE_ASCII for byte in key):
            return [_error(
                f"la clé « {version} » n'est faite que de caractères imprimables (phrase de passe ?) : utiliser "
                "32 octets aléatoires encodés en base64.", hint,
            )]
    for name in FORBIDDEN_SETTINGS:
        value = _setting(name)
        if not value:
            continue
        forms = derived_forms(value)
        for version, key in keys.items():
            if key in forms:
                return [_error(f"la clé « {version} » reprend {name}.", hint)]
    return []

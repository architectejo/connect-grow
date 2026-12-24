"""Contrôle de démarrage : clés de chiffrement des soumissions obligatoires hors développement et test (ADR 0013)."""
import base64
import os

from django.conf import settings
from django.core.checks import Error, register

from . import crypto

MIN_DISTINCT_BYTES = 16  # 32 octets aléatoires en ont en pratique plus de 25


@register()
def check_tender_encryption_keys(app_configs, **kwargs):
    if getattr(settings, 'DJANGO_ENV', 'production') in ('dev', 'test'):
        return []
    hint = (
        "Définir TENDER_ENCRYPTION_KEYS (« v1:<base64 de 32 octets aléatoires> ») et TENDER_ENCRYPTION_ACTIVE, "
        "distincts de SECRET_KEY."
    )
    try:
        keys, _ = crypto.keyring()
    except crypto.EncryptionConfigError as exc:
        return [Error(f"Chiffrement des soumissions d'appels d'offres : {exc}", hint=hint, id='tenders.E001')]
    forbidden = {
        'SECRET_KEY': settings.SECRET_KEY,
        'SOCIAL_TOKEN_KEY': getattr(settings, 'SOCIAL_TOKEN_KEY', '') or '',
        'EVENTS_TICKET_SECRET': getattr(settings, 'EVENTS_TICKET_SECRET', '') or os.environ.get('EVENTS_TICKET_SECRET', ''),
    }
    for key in keys.values():
        if len(set(key)) < MIN_DISTINCT_BYTES:
            return [Error(
                "Chiffrement des soumissions d'appels d'offres : une clé a une entropie trop faible "
                "(octets répétés, zéros).", hint=hint, id='tenders.E001',
            )]
        encoded = base64.b64encode(key).decode('ascii')
        for name, value in forbidden.items():
            if value and (value == encoded or value.encode('utf-8') == key):
                return [Error(
                    f"Chiffrement des soumissions d'appels d'offres : une clé est identique à {name}.",
                    hint=hint, id='tenders.E001',
                )]
    return []

"""Contrôle de démarrage : clés de chiffrement des soumissions obligatoires hors développement et test (ADR 0013)."""
import base64

from django.conf import settings
from django.core.checks import Error, register

from . import crypto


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
    secret = settings.SECRET_KEY.encode('utf-8')
    for key in keys.values():
        if key == secret or base64.b64encode(key) == secret:
            return [Error(
                "Chiffrement des soumissions d'appels d'offres : une clé est identique à SECRET_KEY.",
                hint=hint, id='tenders.E001',
            )]
    return []

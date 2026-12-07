"""Réglages d'environnement du module `payments` (jamais en base, jamais de secret dans le code).

Lus d'abord dans `django.conf.settings` (tests, `override_settings`), puis dans l'environnement.
Aucun repli silencieux vers un fournisseur : un fournisseur absent ou invalide = paiements indisponibles.
"""
import os

from django.conf import settings

_TRUE = {'1', 'true', 'yes', 'on'}


def _get(name, default=''):
    if hasattr(settings, name):
        return getattr(settings, name)
    return os.environ.get(name, default)


def _flag(name):
    value = _get(name, '')
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUE


def environment() -> str:
    """`dev`, `test` ou `production` (DJANGO_ENV ; absent = production, le plus strict)."""
    return (str(_get('DJANGO_ENV', 'production') or 'production')).strip().lower()


def provider_name() -> str:
    return str(_get('PAYMENTS_PROVIDER', '') or '').strip().lower()


def fake_provider_allowed() -> bool:
    """Le faux fournisseur exige l'autorisation explicite ET un environnement hors production (ADR 0009, D13)."""
    return _flag('PAYMENTS_ALLOW_FAKE_PROVIDER') and environment() != 'production'


def fake_webhook_secret() -> str:
    return str(_get('PAYMENTS_FAKE_WEBHOOK_SECRET', '') or '')


def fake_auto_deliver() -> bool:
    """Démonstration : après la création, le faux fournisseur appelle lui-même la vue du webhook (signée)."""
    return _flag('PAYMENTS_FAKE_AUTO_DELIVER') and fake_provider_allowed()


def fake_deliver_delay_seconds() -> float:
    try:
        return max(float(_get('PAYMENTS_FAKE_DELIVER_DELAY_SECONDS', 4)), 0.0)
    except (TypeError, ValueError):
        return 4.0


def demo_staff_bypass() -> bool:
    """Démonstration seulement : tient lieu de seconde authentification du personnel (L1-15 absente)."""
    return _flag('PAYMENTS_DEMO_STAFF_BYPASS') and fake_provider_allowed()

"""Aides de test : diffusion synchrone de l'outbox (les tests désactivent la diffusion immédiate), substitution
temporaire du résolveur des quotas.

Réservé aux tests (`tests*.py`) : aucun module de l'application ne l'importe (vérifié par
`platform_core.tests_quota_guards`)."""
from contextlib import contextmanager

from django.conf import settings

from . import quotas, services


def dispatch_outbox_now(limit=1000) -> dict:
    """Diffuse toutes les livraisons échues, immédiatement."""
    return services.dispatch_due(limit=limit)


def quota_resolver(fn=None, upgrade=None):
    """Remplace le résolveur des quotas le temps d'un bloc (`fn=None` : aucun résolveur), puis restaure celui de
    `payments`. Réservé aux tests : hors du lanceur de tests (`TESTING` faux), `RuntimeError` dès l'appel, avant
    toute substitution ; en fonctionnement, `register_limit_resolver` refuse tout remplacement."""
    if not getattr(settings, 'TESTING', False):
        raise RuntimeError("platform_core.testing.quota_resolver est réservé aux tests (TESTING faux).")
    return _swapped_resolver(fn, upgrade)


@contextmanager
def _swapped_resolver(fn, upgrade):
    saved = (quotas._resolver, quotas._upgrade_resolver)
    quotas._resolver, quotas._upgrade_resolver = fn, upgrade
    try:
        yield
    finally:
        quotas._resolver, quotas._upgrade_resolver = saved


@contextmanager
def quota_unlimited(*capabilities):
    """Neutralise les SEULES capacités données le temps d'un bloc : les autres restent soumises au résolveur en place."""
    resolve, upgrade = quotas._resolver, quotas._upgrade_resolver

    def resolve_others(holder_type, holder_id, capability):
        if capability in capabilities or resolve is None:
            return None
        return resolve(holder_type, holder_id, capability)

    with quota_resolver(resolve_others, upgrade):
        yield

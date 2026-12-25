"""Aides de test : diffusion synchrone de l'outbox (les tests désactivent la diffusion immédiate), substitution
temporaire du résolveur des quotas."""
from contextlib import contextmanager

from . import quotas, services


def dispatch_outbox_now(limit=1000) -> dict:
    """Diffuse toutes les livraisons échues, immédiatement."""
    return services.dispatch_due(limit=limit)


@contextmanager
def quota_resolver(fn=None, upgrade=None):
    """Remplace le résolveur des quotas le temps d'un bloc (`fn=None` : aucun résolveur), puis restaure celui de
    `payments`. Réservé aux tests : en fonctionnement, `register_limit_resolver` refuse tout remplacement."""
    saved = (quotas._resolver, quotas._upgrade_resolver)
    quotas._resolver, quotas._upgrade_resolver = fn, upgrade
    try:
        yield
    finally:
        quotas._resolver, quotas._upgrade_resolver = saved

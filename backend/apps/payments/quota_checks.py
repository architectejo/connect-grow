"""Contrôle Django des quotas de plans (ECA-03) : séparé de `checks.py`, le moteur de paiement ne connaît pas les plans."""
from django.core.checks import Warning, register

from . import conf


@register()
def check_provisional_quotas(app_configs, **kwargs):
    """`payments.W002` : en production, des quotas appliqués reposent encore sur des valeurs provisoires, non
    validées par le client (ADR 0012, D6). Avertissement (jamais bloquant) ; sans effet si la base est absente."""
    if conf.environment() != 'production':
        return []
    from django.db import DatabaseError

    from . import plans_services
    try:
        codes = plans_services.provisional_enforced_limits()
    except DatabaseError:
        return []  # base non migrée (avant `migrate`) : rien à contrôler
    if not codes:
        return []
    return [Warning(
        f"Des quotas de plans appliqués sont encore provisoires : {', '.join(codes)}.",
        hint="Faire valider les valeurs par le client puis passer is_provisional à faux, "
             "ou désactiver « enforce_quotas » dans les réglages des quotas.",
        id='payments.W002',
    )]

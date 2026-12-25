"""Contrôles Django des quotas de plans (ECA-03), séparés de `checks.py` : le moteur de paiement ignore les plans.

Étiquette `database` : ils lisent la base, donc ne s'exécutent qu'avec `migrate`, `check --database default` et le
lanceur de tests (jamais au simple démarrage d'une commande). Base absente ou non migrée : aucun avertissement.
Avertissements seulement, jamais bloquants.
"""
from django.core.checks import Tags, Warning, register
from django.db import DatabaseError

from . import conf


def _read_database(databases, reader):
    """Valeur lue en base, ou `None` si les contrôles de base ne sont pas demandés ou si la base n'est pas prête."""
    if not databases:
        return None
    try:
        return reader()
    except DatabaseError:
        return None  # base non migrée (avant `migrate`) : rien à contrôler


@register(Tags.database)
def check_quota_configuration(app_configs, databases=None, **kwargs):
    """`payments.W001` : une configuration incomplète ouvre un quota sans bruit (échec ouvert, ADR 0012 D1). Tous
    environnements ; silencieux si l'interrupteur des quotas est coupé."""
    from . import plans_services

    problems = _read_database(databases, plans_services.quota_configuration_problems)
    if not problems:
        return []
    return [Warning(
        "Quotas de plans non appliqués faute de configuration : " + '; '.join(problems) + '.',
        hint="Garder un seul produit gratuit actif, publié, portant une ligne de limite pour chaque quota, donner à "
             "chaque ligne de type compte une limite ou « illimité » (back-office : produits et versions), ou "
             "désactiver « enforce_quotas » dans les réglages des quotas.",
        id='payments.W001',
    )]


@register(Tags.database)
def check_provisional_quotas(app_configs, databases=None, **kwargs):
    """`payments.W002` : en production, des quotas appliqués reposent encore sur des valeurs provisoires, non
    validées par le client (ADR 0012, D6). Plans de démonstration exclus (jamais vendus en production), socle gratuit
    toujours inclus (appliqué à tous)."""
    if conf.environment() != 'production':
        return []
    from . import plans_services

    codes = _read_database(databases, plans_services.provisional_enforced_limits)
    if not codes:
        return []
    return [Warning(
        f"Des quotas de plans appliqués sont encore provisoires : {', '.join(codes)}.",
        hint="Une version publiée ne se modifie pas : faire valider les valeurs par le client, publier une nouvelle "
             "version définitive (is_provisional à faux) et y migrer les droits, ou désactiver « enforce_quotas » "
             "dans les réglages des quotas.",
        id='payments.W002',
    )]

"""Contrôles de configuration (system checks Django) : `common.E001` (tag security), `common.W001` (tag database)."""
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.db import DatabaseError


@register(Tags.security)
def check_num_proxies(app_configs, **kwargs):
    """Hors développement, NUM_PROXIES=0 est une erreur de configuration : derrière Nginx,
    tous les clients partageraient l'IP du proxy (throttles par IP inopérants ou injustes).
    Ignoré en développement (DEBUG) et pendant les tests (TESTING)."""
    if settings.DEBUG or getattr(settings, 'TESTING', False):
        return []
    if settings.REST_FRAMEWORK.get('NUM_PROXIES', 0) == 0:
        return [Error(
            "NUM_PROXIES vaut 0 alors que DEBUG est désactivé.",
            hint=(
                "Derrière Nginx, définir NUM_PROXIES=1 (et BEHIND_PROXY=True) dans l'environnement, avec "
                "`proxy_set_header X-Forwarded-For $remote_addr;`. Sans proxy devant l'application, "
                "utiliser DEBUG=True uniquement en développement."
            ),
            id='common.E001',
        )]
    return []


@register(Tags.database)
def check_orphan_settings_rows(app_configs, databases=None, **kwargs):
    """`common.W001` : des réglages à ligne unique ont des lignes orphelines (clé autre que `SINGLETON_ID`, créées au
    back-office avant ECA-03 Q1). Jamais lues par l'application : la valeur saisie y reste sans effet. Étiquette
    `database` : ne s'exécute qu'avec `migrate`, `check --database default` et le lanceur de tests ; base absente ou
    non migrée : rien à signaler. Avertissement seulement, jamais bloquant."""
    if not databases:
        return []
    from .singletons import models_with_orphan_rows

    try:
        labels = models_with_orphan_rows()
    except DatabaseError:
        return []  # base non migrée (avant `migrate`)
    if not labels:
        return []
    return [Warning(
        f"Réglages avec des lignes orphelines, sans effet : {', '.join(labels)}.",
        hint="Lancer `python manage.py repair_singleton_settings --dry-run` pour voir les valeurs de chaque ligne et "
             "la commande à lancer pour trancher (backend/README.md, « Après déploiement »).",
        id='common.W001',
    )]

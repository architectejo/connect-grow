"""Interrupteurs de fonctionnalités (L1-15) : catalogue, lecture, modification journalisée et garde centrale.

La garde est UN middleware (`middleware.FeatureSwitchMiddleware`) : une fonction coupée refuse (403 `feature_disabled`)
toute écriture sur ses routes, sans modifier chaque vue. Les lectures restent permises (le contenu déjà publié ne
disparaît pas) ; le personnel (`staff/`) n'est jamais bloqué. Les interrupteurs propres à un module (réglages
`*_enabled` des événements, dons, abonnements, promotions) restent valables : les deux se cumulent.
"""
import re
from dataclasses import dataclass

from django.db import transaction

from apps.common.exception_handler import CodedAPIException

from .models import FeatureFlag

DISABLED_MESSAGE = "Cette fonctionnalité est momentanément indisponible."


@dataclass(frozen=True)
class FeatureSpec:
    key: str
    label: str
    rules: tuple  # motifs de chemin (écritures) couverts par l'interrupteur
    allow_delete: bool = False  # retrait (consentement, appareil) toujours permis : droit de l'utilisateur


_API = r'^/api/v1/'
FEATURES = {spec.key: spec for spec in (
    FeatureSpec('events', "Événements", (_API + r'events/(?!staff/)',)),
    FeatureSpec('ticketing', "Billetterie",
                (_API + r'events/[^/]+/orders/$', _API + r'events/manage/[^/]+/(ticket-types|check-in)/')),
    FeatureSpec('jobs', "Offres d'emploi", (_API + r'jobs/',)),
    FeatureSpec('tenders', "Appels d'offres", (_API + r'tenders/',)),
    FeatureSpec('campaigns', "Campagnes et dons", (_API + r'campaigns/(?!staff/)',)),
    FeatureSpec('subscriptions', "Abonnements", (_API + r'subscriptions/(?!staff/)',)),
    FeatureSpec('messaging', "Messagerie",
                (_API + r'interactions/(conversations|messages)/', _API + r'interactions/contacts/$')),
    FeatureSpec('geolocation', "Géolocalisation", (_API + r'geo/',), allow_delete=True),
    FeatureSpec('push', "Notifications push", (_API + r'interactions/push/',), allow_delete=True),
)}
_COMPILED = {key: tuple(re.compile(rule) for rule in spec.rules) for key, spec in FEATURES.items()}
SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})


def feature_for_path(path, method='POST'):
    """Clés des interrupteurs qui couvrent cette écriture."""
    return [
        key for key, rules in _COMPILED.items()
        if any(rule.search(path) for rule in rules) and not (method == 'DELETE' and FEATURES[key].allow_delete)
    ]


def _states() -> dict:
    states = {key: True for key in FEATURES}
    states.update({k: v for k, v in FeatureFlag.objects.values_list('key', 'enabled') if k in FEATURES})
    return states


def is_enabled(key) -> bool:
    if key not in FEATURES:
        raise KeyError(key)
    row = FeatureFlag.objects.filter(key=key).values_list('enabled', flat=True).first()
    return True if row is None else row


def get_all() -> list:
    states = _states()
    return [{'key': key, 'label': spec.label, 'enabled': states[key]} for key, spec in FEATURES.items()]


def get_public_flags() -> dict:
    """`{<clé>_enabled: bool}` pour `/config/features/` (aucune donnée personnelle)."""
    return {f'{key}_enabled': value for key, value in _states().items()}


def disabled_among(keys) -> list:
    if not keys:
        return []
    return list(FeatureFlag.objects.filter(key__in=keys, enabled=False).values_list('key', flat=True))


def set_enabled(key, enabled, on_change=None):
    """Change un interrupteur ; `on_change(flag, ancienne_valeur)` est appelée dans la même transaction (journal
    d'audit, fourni par l'appelant : ce module n'importe aucun autre domaine). Droit et seconde authentification sont
    contrôlés par l'appelant."""
    if key not in FEATURES:
        raise CodedAPIException("Fonctionnalité inconnue.", 'unknown_feature', 404)
    if not isinstance(enabled, bool):
        raise CodedAPIException({'enabled': ["Un booléen est attendu."]}, 'invalid', 400)
    with transaction.atomic():
        flag, _ = FeatureFlag.objects.get_or_create(key=key)
        old = flag.enabled
        flag.enabled = enabled
        flag.save(update_fields=['enabled', 'updated_at'])
        if on_change is not None:
            on_change(flag, old)
    return {'key': key, 'label': FEATURES[key].label, 'enabled': enabled}

"""Passerelle neutre d'application des quotas des plans (ADR 0012, D1 ; ECA-03).

Pourquoi ici : `payments` connaît les plans et importe `marketplace` / `identity` ; ceux-ci ne peuvent donc pas
importer `payments`. Ils passent par ce module, déjà commun à tous les domaines. Aucun prix, aucun nom de plan,
aucun droit ne transite : seulement une limite chiffrée par capacité.

CONTRAT D'USAGE (pour les modules propriétaires des objets comptés)
-------------------------------------------------------------------
1. Appeler `ensure_room` APRÈS l'autorisation (un refus de permission prime toujours : un quota n'est jamais
   un droit d'accès, règle 2) et AVANT l'écriture.
2. La passerelle NE COMPTE PAS : l'appelant fournit `used` (entier), calculé à la source (sa propre table) DANS la
   transaction qui écrit, SOUS un verrou de son domaine (`lock_row` en première instruction). Sans ce verrou,
   deux requêtes simultanées pourraient dépasser la limite.
3. `adding` = nombre d'unités que l'opération ajoute (0 : rien à vérifier, retour immédiat). `used` ou `adding`
   négatif est une erreur de l'appelant (`ValueError`), comme un type faux (`TypeError`), même sans résolveur.
4. N'appeler que pour un ACCROISSEMENT. Pause, vente, suppression, départ, expiration ne sont jamais bloqués.
5. Échec ouvert : sans résolveur, sans ligne de limite pour la capacité, avec une limite illimitée ou sans valeur
   (`Limit(limit=None)`, y compris une ligne mal saisie d'un plan payé), ou si les quotas sont désactivés au
   back-office (le résolveur renvoie alors `None`), l'opération passe. `payments.W001` signale les configurations
   qui ouvrent ainsi un quota sans bruit ; le résolveur les journalise une fois par processus.
6. `EntitlementDenied` (403, code `DENY_ENTITLEMENT`) annule la transaction de l'appelant ; ne jamais
   l'attraper pour le transformer en refus de permission. Son texte `detail` est générique et SANS chiffres : le
   front fabrique son message depuis le bloc `entitlement` (ADR 0012, D7).
7. `has_room` fait le même calcul SANS lever ni exposer de chiffres. Il sert quand l'acteur n'a pas le droit de voir
   le plan : l'acceptation d'une invitation par l'invité (ECA-03 Q3) l'appelle et renvoie son propre refus neutre
   `team_full` (409, ni limite ni usage). Ne jamais renvoyer à un tiers le corps de `EntitlementDenied`.
8. Mode STOCK seulement (offres actives, membres d'équipe). Les crédits de promotion (`CAP-PROMO-CREDIT`, mode
   FLOW, ECA-03 Q4) ne passent PAS par `ensure_room` : le résolveur renvoie `None` pour eux ; `payments` calcule
   le solde sous son verrou du titulaire et lève directement `EntitlementDenied` (`limit` = crédits donnés,
   `used` = crédits utilisés).
9. `upgrade_available` n'est calculé qu'au refus, par le second crochet du résolveur appelé juste avant de lever :
   une opération qui passe ne paie aucune lecture du catalogue des plans.
"""
from dataclasses import dataclass
from typing import Callable, Optional

from apps.common.exception_handler import CodedAPIException

DENY_ENTITLEMENT = 'DENY_ENTITLEMENT'
REASON_LIMIT_REACHED = 'limit_reached'


@dataclass(frozen=True)
class Limit:
    """Limite effective d'un titulaire pour une capacité de type compte.

    `unlimited=True` : jamais de refus. `limit=None` avec `unlimited=False` (ligne mal saisie, refusée par la
    validation du catalogue et signalée par `payments.W001`) laisse AUSSI passer : une configuration incomplète ne
    bloque jamais la plateforme (échec ouvert, contrat point 5)."""
    limit: Optional[int]
    unlimited: bool = False
    provisional: bool = False


class EntitlementDenied(CodedAPIException):
    """Quota atteint (403, `DENY_ENTITLEMENT`). Corps : `detail` (générique, sans chiffres), `code`,
    `entitlement{capability, reason, limit, used, upgrade_available}`. Jamais de prix, de nom de plan ni de donnée
    personnelle."""

    def __init__(self, capability, *, limit, used, upgrade_available=False):
        super().__init__(
            "La limite incluse dans votre formule est atteinte pour cette action.", DENY_ENTITLEMENT, 403,
            extra={'entitlement': {
                'capability': capability, 'reason': REASON_LIMIT_REACHED, 'limit': limit, 'used': used,
                'upgrade_available': bool(upgrade_available),
            }},
        )


# `fn(holder_type, holder_id, capability) -> Limit | None`
LimitResolver = Callable[[str, object, str], Optional[Limit]]
# `fn(holder_type, holder_id, capability, limit) -> bool` : appelé seulement au refus.
UpgradeResolver = Callable[[str, object, str, Limit], bool]

_resolver: Optional[LimitResolver] = None
_upgrade_resolver: Optional[UpgradeResolver] = None


def register_limit_resolver(fn: LimitResolver, *, upgrade: Optional[UpgradeResolver] = None) -> None:
    """Enregistre LE résolveur des limites et, facultativement, le crochet `upgrade` (un plan vendable offre-t-il
    davantage ?), appelé seulement au refus. Enregistrement unique : une fois posé, le couple (résolveur, crochet) ne
    peut être ni remplacé ni effacé. Un autre résolveur, ou le même avec un autre crochet (ou sans crochet), lève
    `RuntimeError` (deux modules qui se disputent les quotas sont une erreur de câblage) ; réenregistrer exactement le
    même couple est permis (`AppConfig.ready()` rejoué). Aucun retrait possible ici : les tests passent par
    `platform_core.testing.quota_resolver`, qui restaure l'état à la sortie."""
    global _resolver, _upgrade_resolver
    if not callable(fn):
        raise TypeError("Le résolveur de quotas doit être une fonction.")
    if upgrade is not None and not callable(upgrade):
        raise TypeError("Le crochet `upgrade` des quotas doit être une fonction.")
    if _resolver is not None:
        if _resolver is fn and _upgrade_resolver is upgrade:
            return
        if _resolver is not fn:
            raise RuntimeError("Un résolveur de quotas est déjà enregistré : il ne peut pas être remplacé.")
        raise RuntimeError("Le crochet `upgrade` du résolveur de quotas est déjà fixé : il ne peut être ni remplacé "
                           "ni effacé.")
    _resolver, _upgrade_resolver = fn, upgrade


def get_limit(holder_type, holder_id, capability) -> Optional[Limit]:
    if _resolver is None:
        return None
    return _resolver(holder_type, holder_id, capability)


def _require_int(name, value):
    """Entier positif ou nul : un type faux lève `TypeError`, une valeur négative `ValueError` (erreur de l'appelant,
    qui ouvrirait sinon le quota sans bruit)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"`{name}` doit être un entier (reçu : {type(value).__name__}).")
    if value < 0:
        raise ValueError(f"`{name}` ne peut pas être négatif (reçu : {value}).")


def _blocking_limit(holder_type, holder_id, capability, used, adding) -> Optional[Limit]:
    """Limite qui refuse l'opération, ou `None` si elle passe (contrat points 3 et 5)."""
    _require_int('used', used)
    _require_int('adding', adding)
    if adding == 0:
        return None
    resolved = get_limit(holder_type, holder_id, capability)
    if resolved is None or resolved.unlimited or resolved.limit is None:
        return None
    return resolved if used + adding > resolved.limit else None


def has_room(holder_type, holder_id, capability, *, used: int, adding: int = 1) -> bool:
    """Même calcul qu'`ensure_room`, sans lever : pour un refus neutre, sans chiffres (contrat point 7)."""
    return _blocking_limit(holder_type, holder_id, capability, used, adding) is None


def ensure_room(holder_type, holder_id, capability, *, used: int, adding: int = 1) -> None:
    """Lève `EntitlementDenied` si `used + adding` dépasse la limite effective. Voir le contrat en tête de module."""
    blocking = _blocking_limit(holder_type, holder_id, capability, used, adding)
    if blocking is None:
        return
    upgrade = _upgrade_resolver is not None and bool(_upgrade_resolver(holder_type, holder_id, capability, blocking))
    raise EntitlementDenied(capability, limit=blocking.limit, used=used, upgrade_available=upgrade)


# --- Anti-inondation du journal ENTITLEMENT_LIMIT_REACHED (ECA-03 §7) ---
LIMIT_REACHED_AUDIT_WINDOW = 600  # secondes


def claim_limit_reached_audit(holder_type, holder_id, capability):
    """Vrai si ce refus doit être journalisé : au plus une trace par
    (titulaire, capacité) et par fenêtre de 10 minutes (cache par défaut)."""
    from django.core.cache import cache

    key = f"quota-audit:{holder_type}:{holder_id}:{capability}"
    return cache.add(key, 1, LIMIT_REACHED_AUDIT_WINDOW)

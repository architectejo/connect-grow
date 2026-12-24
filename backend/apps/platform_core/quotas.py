"""Passerelle neutre d'application des quotas des plans (ADR 0012, D1 ; ECA-03).

Pourquoi ici : `payments` connaît les plans et importe `marketplace` / `identity` ; ceux-ci ne peuvent donc pas
importer `payments`. Ils passent par ce module, déjà commun à tous les domaines. Aucun prix, aucun nom de plan,
aucun droit ne transite : seulement une limite chiffrée par capacité.

CONTRAT D'USAGE (pour les modules propriétaires des objets comptés)
-------------------------------------------------------------------
1. Appeler `ensure_room` APRÈS l'autorisation (un refus de permission prime toujours : un quota n'est jamais
   un droit d'accès, règle 2) et AVANT l'écriture.
2. La passerelle NE COMPTE PAS : l'appelant fournit `used`, calculé à la source (sa propre table) DANS la
   transaction qui écrit, SOUS un verrou de son domaine (`lock_row` en première instruction). Sans ce verrou,
   deux requêtes simultanées pourraient dépasser la limite.
3. `adding` = nombre d'unités que l'opération ajoute (0 : rien à vérifier, retour immédiat).
4. N'appeler que pour un ACCROISSEMENT. Pause, vente, suppression, départ, expiration ne sont jamais bloqués.
5. Échec ouvert : sans résolveur, sans ligne de limite pour la capacité, ou si les quotas sont désactivés au
   back-office (le résolveur renvoie alors `None`), l'opération passe.
6. `EntitlementDenied` (403, code `DENY_ENTITLEMENT`) annule la transaction de l'appelant ; ne jamais
   l'attraper pour le transformer en refus de permission.
"""
from dataclasses import dataclass
from typing import Callable, Optional

from apps.common.exception_handler import CodedAPIException

DENY_ENTITLEMENT = 'DENY_ENTITLEMENT'
REASON_LIMIT_REACHED = 'limit_reached'


@dataclass(frozen=True)
class Limit:
    """Limite effective d'un titulaire pour une capacité. `limit` est `None` si illimité."""
    limit: Optional[int]
    unlimited: bool = False
    provisional: bool = False
    upgrade_available: bool = False


class EntitlementDenied(CodedAPIException):
    """Quota atteint (403, `DENY_ENTITLEMENT`). Corps : `detail`, `code`, `entitlement{capability, reason, limit,
    used, upgrade_available}`. Jamais de prix, de nom de plan ni de donnée personnelle."""

    def __init__(self, capability, *, limit, used, upgrade_available=False):
        super().__init__(
            "La limite incluse dans votre formule est atteinte pour cette action.", DENY_ENTITLEMENT, 403,
            extra={'entitlement': {
                'capability': capability, 'reason': REASON_LIMIT_REACHED, 'limit': limit, 'used': used,
                'upgrade_available': bool(upgrade_available),
            }},
        )


_resolver: Optional[Callable] = None


def register_limit_resolver(fn: Optional[Callable]) -> None:
    """`fn(holder_type, holder_id, capability) -> Limit | None`. Un seul résolveur (le dernier enregistré).
    `None` retire le résolveur (tests)."""
    global _resolver
    _resolver = fn


def get_limit(holder_type, holder_id, capability) -> Optional[Limit]:
    if _resolver is None:
        return None
    return _resolver(holder_type, holder_id, capability)


def ensure_room(holder_type, holder_id, capability, *, used: int, adding: int = 1) -> None:
    """Lève `EntitlementDenied` si `used + adding` dépasse la limite effective. Voir le contrat en tête de module."""
    if adding <= 0:
        return
    resolved = get_limit(holder_type, holder_id, capability)
    if resolved is None or resolved.unlimited or resolved.limit is None:
        return
    if used + adding > resolved.limit:
        raise EntitlementDenied(
            capability, limit=resolved.limit, used=used, upgrade_available=resolved.upgrade_available)

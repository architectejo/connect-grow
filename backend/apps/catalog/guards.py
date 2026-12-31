"""Protection des communes en cours d'usage (ECA-08-C) : ni suppression, ni changement de ville ; refus journalisé
(règle 12). Aucun modèle importé ici : `models` s'appuie sur ce module.

Le refus est journalisé AVANT de lever : un appelant qui ouvre lui-même une transaction et laisse remonter l'exception
annule aussi la trace. Le back-office, lui, refuse sans lever.

Contournent la garde : `city.communes.add()` / `set()` (mise à jour par le gestionnaire de base) et
`Commune.objects.bulk_create(update_conflicts=True)`. Ne pas les employer pour changer la ville d'une commune."""
from rest_framework import status
from rest_framework.exceptions import APIException

from apps.common import commune_usage

ACTION_DELETE_REFUSED = 'COMMUNE_DELETE_REFUSED'
ACTION_MOVE_REFUSED = 'COMMUNE_MOVE_REFUSED'
REASON = 'open_promotion'


class CommuneInUse(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = 'commune_in_use'

    def __init__(self, communes):
        names = ', '.join(sorted(commune.name for commune in communes))
        super().__init__(
            f"Commune visée par une promotion en cours ({names}) : elle ne peut être ni supprimée ni déplacée.")


def blocked_communes(communes) -> list:
    """Communes de la liste qui sont en cours d'usage."""
    communes = list(communes)
    used = commune_usage.communes_in_use([commune.pk for commune in communes])
    return [commune for commune in communes if commune.pk in used]


def journal_refusal(actor, communes, action, extra='') -> None:
    """Une entrée par commune refusée. `actor` nul : action du système ou hors requête."""
    from apps.moderation.services import record_audit  # tardif : ce module est chargé avec les modèles

    for commune in communes:
        details = f'commune={commune.name}; reason={REASON}'
        record_audit(actor, action, target=commune, details=f'{details}; {extra}' if extra else details)


def ensure_unused(communes, action, extra='') -> None:
    """Garde des écritures par l'ORM (hors back-office) : journalise puis refuse."""
    blocked = blocked_communes(communes)
    if blocked:
        journal_refusal(None, blocked, action, extra)
        raise CommuneInUse(blocked)

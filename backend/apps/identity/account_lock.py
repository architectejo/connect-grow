"""Verrou et relecture d'un compte avant une écriture.

Une requête garde le compte lu à son début. L'enregistrer en entier rétablirait des droits retirés entre-temps, ou
recréerait un compte supprimé : on verrouille le compte, on le relit, puis on n'écrit que les champs voulus."""
import hashlib
import json

from django.db.models import F
from rest_framework.exceptions import AuthenticationFailed

from .models import User


def lock_account(user_id) -> bool:
    """Verrouille le compte jusqu'à la fin de la transaction ; faux s'il a été supprimé.

    Écriture neutre plutôt que `select_for_update`, que SQLite ignore. Django compte aussi les lignes inchangées, y
    compris sous MySQL : zéro veut dire que le compte n'existe plus."""
    return bool(User.objects.filter(pk=user_id).update(is_active=F('is_active')))


def lock_and_reload_account(user_id):
    """Compte verrouillé puis relu en base : ses valeurs ne peuvent plus changer jusqu'à la fin de la transaction.
    `None` s'il a été supprimé."""
    return User.objects.get(pk=user_id) if lock_account(user_id) else None


def account_deleted() -> AuthenticationFailed:
    """401 `user_not_found` : le compte de la requête a été supprimé pendant qu'elle s'exécutait."""
    return AuthenticationFailed("Ce compte n'existe plus.", 'user_not_found')


def rights_fingerprint(user) -> str:
    """Empreinte des droits d'un compte : actif, membre du personnel, superutilisateur, groupes et permissions directes.
    Deux empreintes différentes : ses droits ont changé entre les deux lectures."""
    state = [
        user.is_active, user.is_staff, user.is_superuser,
        *(sorted(relation.values_list('pk', flat=True)) for relation in (user.groups, user.user_permissions)),
    ]
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()

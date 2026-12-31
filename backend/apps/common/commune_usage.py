"""Registre des usages qui interdisent de supprimer ou de déplacer une commune (ECA-08-C).

`catalog` possède les communes mais ne connaît pas les domaines qui s'en servent : chacun déclare ici, au démarrage,
une lecture par lot. Aucun modèle ni logique métier : un simple point d'extension."""
from typing import Callable, Iterable

_providers: dict = {}


def register(name: str, provider: Callable[[list], Iterable]) -> None:
    """`provider(commune_ids)` rend le sous-ensemble des identifiants en cours d'usage. Idempotent par `name`."""
    _providers[name] = provider


def communes_in_use(commune_ids: list) -> set:
    used = set()
    if commune_ids:
        for provider in _providers.values():
            used.update(provider(commune_ids))
    return used

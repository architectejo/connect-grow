"""Crochet de seconde authentification du personnel (ADR 0009, D12).

Tant que L1-15 n'existe pas, il refuse : aucune action financière manuelle n'est permise « temporairement ».
Seule exception, pour la démonstration : PAYMENTS_DEMO_STAFF_BYPASS, qui ne fonctionne qu'avec le faux fournisseur
dans un environnement hors production. L1-15 remplace cette fonction.
"""
from . import conf


def second_factor_ok(actor) -> bool:
    return conf.demo_staff_bypass()

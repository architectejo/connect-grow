"""Seconde authentification du personnel pour les actions financières (ADR 0009, D12 ; L1-15).

Elle est fournie par l'OTP de « step-up » du back-office (`identity.step_up`), valable une durée courte configurable.
Seule exception, pour la démonstration : PAYMENTS_DEMO_STAFF_BYPASS, qui ne fonctionne qu'avec le faux fournisseur
dans un environnement hors production.
"""
from apps.identity import step_up

from . import conf


def second_factor_ok(actor) -> bool:
    return conf.demo_staff_bypass() or step_up.has_step_up(actor)

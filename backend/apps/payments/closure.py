"""Obligations ouvertes de fermeture d'une organisation (ADR 0011 §6.4) : lecture seule, codes seulement.

- `payments_open` : un paiement non final (initié, en cours, à rapprocher) dont l'organisation est le payeur ou le bénéficiaire ;
- `refunds_open` : un remboursement non terminé (demandé, approuvé, transmis) sur un tel paiement.
Fichier séparé de `services.py` : registre déclaré dans `IDENTITY_CLOSURE_OBLIGATION_PROVIDERS`."""
from django.db.models import Q

from . import states
from .models import Payment, Refund

OPEN_PAYMENT_STATUSES = states.OPEN_STATUSES + (states.RECONCILIATION_REQUIRED,)
OPEN_REFUND_STATUSES = (states.R_REQUESTED, states.R_APPROVED, states.R_SUBMITTED)


def _involving(prefix, context_type, context_id):
    return (Q(**{f'{prefix}payer_context_type': context_type, f'{prefix}payer_context_id': context_id})
            | Q(**{f'{prefix}beneficiary_type': context_type, f'{prefix}beneficiary_id': context_id}))


def open_closure_obligations(context_type, context_id) -> list:
    codes = []
    if Payment.objects.filter(_involving('', context_type, context_id), status__in=OPEN_PAYMENT_STATUSES).exists():
        codes.append('payments_open')
    if Refund.objects.filter(_involving('payment__', context_type, context_id), status__in=OPEN_REFUND_STATUSES).exists():
        codes.append('refunds_open')
    return codes

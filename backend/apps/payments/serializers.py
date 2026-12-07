"""Représentations JSON de l'API (dictionnaires explicites : aucune donnée non listée ne sort).

Le numéro de téléphone n'est jamais stocké ni renvoyé : seul `msisdn_masked` (4 derniers chiffres) l'est.
Montants en chaînes décimales ; dates ISO 8601 UTC (sérialisées par DRF).
"""
from . import states


def payment_dict(payment):
    paid = payment.status == states.SUCCESSFUL
    masked = f'****{payment.msisdn_last4}' if payment.msisdn_last4 else None
    return {
        'id': str(payment.id), 'reference': payment.public_reference, 'status': payment.status,
        'status_reason': payment.status_reason, 'is_final': payment.status in states.FINAL_STATUSES, 'is_paid': paid,
        'purpose': {'type': payment.purpose_type, 'id': str(payment.purpose_id)},
        'payer_context': {'type': payment.payer_context_type, 'id': str(payment.payer_context_id)},
        'item_amount': str(payment.item_amount), 'provider_fee': str(payment.provider_fee),
        'total_amount': str(payment.total_amount), 'currency': payment.currency, 'method': payment.method,
        'msisdn_masked': masked, 'expires_at': payment.expires_at, 'confirmed_at': payment.confirmed_at,
        'created_at': payment.created_at,
        # Reçu de paiement (jamais « facture » : Q-CLI14) ; `title` est un code que le front traduit.
        'receipt': {
            'title': 'RECEIPT', 'number': payment.public_reference, 'paid_at': payment.confirmed_at,
            'item_amount': str(payment.item_amount), 'provider_fee': str(payment.provider_fee),
            'total_amount': str(payment.total_amount), 'currency': payment.currency, 'method': payment.method,
            'msisdn_masked': masked,
        } if paid else None,
    }


def refund_dict(refund):
    return {
        'id': str(refund.id), 'reference': refund.public_reference, 'status': refund.status,
        'payment_id': str(refund.payment_id), 'amount': str(refund.amount), 'currency': refund.currency,
        'reason_code': refund.reason_code, 'source': refund.source, 'created_at': refund.created_at,
        'refunded_at': refund.refunded_at,
    }


def case_dict(case):
    return {
        'id': str(case.id), 'case_type': case.case_type, 'status': case.status, 'detail_code': case.detail_code,
        'payment_id': str(case.payment_id) if case.payment_id else None, 'created_at': case.created_at,
        'resolution_code': case.resolution_code, 'resolved_at': case.resolved_at,
    }

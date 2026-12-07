"""Abonnés de `payments` : les objets payés (plans, promotions) réagissent aux événements du moteur de paiement.

Contrat d'idempotence (ADR 0009 §10) : un événement peut être livré plus d'une fois ; chaque abonné filtre
`purpose_type` (il ignore sans erreur ce qui ne le concerne pas), vérifie le montant contre son propre objet
et ne produit aucun second effet. Aucun appel externe dans un abonné.
"""
from apps.platform_core.registry import subscribe

from . import plans_services, promotions_services


@subscribe('payments.payment_succeeded', name='payments.activate_plan_on_payment')
def activate_plan_on_payment(event):
    plans_services.on_payment_succeeded(event.payload)


@subscribe('payments.payment_succeeded', name='payments.activate_promotion_on_payment')
def activate_promotion_on_payment(event):
    promotions_services.on_payment_succeeded(event.payload)


@subscribe('payments.payment_closed', name='payments.close_plan_on_payment_end')
def close_plan_on_payment_end(event):
    plans_services.on_payment_closed(event.payload)


@subscribe('payments.payment_closed', name='payments.close_promotion_on_payment_end')
def close_promotion_on_payment_end(event):
    promotions_services.on_payment_closed(event.payload)


@subscribe('payments.refund_changed', name='payments.reevaluate_plan_on_refund')
def reevaluate_plan_on_refund(event):
    plans_services.on_refund_changed(event.payload)


@subscribe('payments.refund_changed', name='payments.reevaluate_promotion_on_refund')
def reevaluate_promotion_on_refund(event):
    promotions_services.on_refund_changed(event.payload)

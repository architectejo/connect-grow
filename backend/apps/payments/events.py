"""Abonnés de `payments` : les objets payés (plans, promotions) réagissent aux événements du moteur de paiement.

Contrat d'idempotence (ADR 0009 §10) : un événement peut être livré plus d'une fois ; chaque abonné filtre
`purpose_type` (il ignore sans erreur ce qui ne le concerne pas), vérifie le montant contre son propre objet
et ne produit aucun second effet. Aucun appel externe dans un abonné.
"""
from django.utils.dateparse import parse_datetime

from apps.common.utils import parse_uuid
from apps.platform_core.registry import PermanentEventError, subscribe

from . import plans_services, promotions_services, services
from .models import Promotion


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
    # Couplage voulu dans UN abonné : l'outbox l'exécute dans une seule transaction (un échec du second appel annule
    # aussi la suspension du droit, et la reprise rejoue les deux). Ordre : le droit est suspendu avant qu'on cherche
    # les promotions qu'il a financées. Ne pas séparer en deux abonnés.
    promotions_services.on_plan_refunded(event.payload)


@subscribe('payments.refund_changed', name='payments.reevaluate_promotion_on_refund')
def reevaluate_promotion_on_refund(event):
    promotions_services.on_refund_changed(event.payload)


@subscribe('events.event_cancelled', name='payments.suspend_promotions_on_event_cancellation')
def suspend_promotions_on_event_cancellation(event):
    promotions_services.on_target_ended(
        Promotion.TARGET_EVENT, parse_uuid(event.payload.get('event_id')), occurred_at=event.created_at)


@subscribe('events.event_removed', name='payments.suspend_promotions_on_event_removal')
def suspend_promotions_on_event_removal(event):
    # La cible a disparu à la mise en corbeille, pas à la purge : la promotion est souvent échue entre les deux.
    trashed_at = parse_datetime(event.payload.get('trashed_at') or '')
    promotions_services.on_target_ended(
        Promotion.TARGET_EVENT, parse_uuid(event.payload.get('event_id')), occurred_at=trashed_at or event.created_at)


@subscribe('jobs.offer_removed', name='payments.suspend_promotions_on_job_removal')
def suspend_promotions_on_job_removal(event):
    promotions_services.on_target_ended(
        Promotion.TARGET_JOB, parse_uuid(event.payload.get('offer_id')), occurred_at=event.created_at)


@subscribe('campaigns.campaign_closed', name='payments.suspend_promotions_on_campaign_closure')
def suspend_promotions_on_campaign_closure(event):
    ended_at = parse_datetime(event.payload.get('ended_at') or '')
    promotions_services.on_target_ended(
        Promotion.TARGET_CAMPAIGN, parse_uuid(event.payload.get('campaign_id')),
        occurred_at=ended_at or event.created_at)


@subscribe('events.ticket_refund_required', name='payments.open_refund_request_for_ticket')
def open_refund_request_for_ticket(event):
    """Billet payé devenu sans objet (annulation, places épuisées) : demande de remboursement à approuver."""
    data = event.payload
    payment_id = parse_uuid(data.get('payment_id'))
    payment = services.get_payment(payment_id) if payment_id else None
    if payment is None or payment.purpose_type != 'ticket' or str(payment.purpose_id) != data.get('order_id'):
        raise PermanentEventError("paiement de billet inconnu")
    services.open_refund_request(
        payment.id, reason_code=str(data.get('reason_code') or 'event_cancelled'),
        idempotency_key=f"ticket-refund:{data['order_id']}", requested_by_id=parse_uuid(data.get('requested_by_id')),
    )

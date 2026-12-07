"""Entrées (validation DRF) et représentations JSON (dictionnaires explicites : rien d'autre ne sort).

Le propriétaire d'une formule ne voit de ses abonnés qu'un nom d'affichage public (règle 10).
"""
from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.common.contexts import CONTEXT_USER
from apps.identity import services as identity_services
from apps.payments import services as payment_services
from apps.payments.serializers import payment_dict

from . import services
from .models import PERIOD_CHOICES, SubscriptionCharge


class PlanInput(serializers.Serializer):
    name = serializers.CharField(min_length=3, max_length=80)
    description = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    currency = serializers.ChoiceField(choices=('USD', 'CDF'))
    period = serializers.ChoiceField(choices=[value for value, _ in PERIOD_CHOICES])
    is_active = serializers.BooleanField(required=False)


def iso(value):
    return serializers.DateTimeField().to_representation(value) if value else None


def _absolute(request, path):
    return request.build_absolute_uri(path) if path else None


def _owner(request, summary, owner_type, owner_id):
    return {
        'type': owner_type, 'id': str(owner_id), 'display_name': summary.display_name if summary else None,
        'photo': _absolute(request, summary.photo) if summary else None,
    }


class PlanPresenter:
    def __init__(self, request, plans, managed=False):
        plans = list(plans)
        self.request = request
        self.owners = identity_services.get_seller_summaries([(p.owner_context_type, p.owner_context_id) for p in plans])
        self.counts = services.plan_counts([p.pk for p in plans]) if managed else {}

    def plan(self, plan, managed=False):
        summary = self.owners.get((plan.owner_context_type, plan.owner_context_id))
        data = {
            'id': str(plan.pk), 'name': plan.name, 'description': plan.description, 'price': str(plan.price),
            'currency': plan.currency, 'period': plan.period, 'is_active': plan.is_active,
            'owner': _owner(self.request, summary, plan.owner_context_type, plan.owner_context_id),
        }
        if managed:
            counts = self.counts[plan.pk]
            data.update(created_at=iso(plan.created_at), locked=counts['locked'],
                        active_subscribers=counts['active'], subscribers_count=counts['subscribers'])
        return data


class SubscriptionPresenter:
    """Abonnements d'une page, avec formules, propriétaires, périodes et paiements lus par lot."""

    def __init__(self, request, subscriptions):
        subscriptions = list(subscriptions)
        self.request = request
        self.config = services.get_settings()
        self.now = timezone.now()
        self.owners = identity_services.get_seller_summaries(
            [(s.plan.owner_context_type, s.plan.owner_context_id) for s in subscriptions])
        self.charges = services.charges_of([s.pk for s in subscriptions])
        payment_ids = [c.payment_id for rows in self.charges.values() for c in rows if c.payment_id]
        self.payments = payment_services.get_payments_by_ids(payment_ids)

    def charge(self, charge: SubscriptionCharge):
        payment = self.payments.get(charge.payment_id) if charge.payment_id else None
        return {
            'id': str(charge.pk), 'sequence': charge.sequence, 'status': charge.status,
            'amount': str(charge.amount), 'currency': charge.currency, 'period_start': iso(charge.period_start),
            'period_end': iso(charge.period_end), 'paid_at': iso(charge.paid_at),
            'payment': payment_dict(payment) if payment else None,
        }

    def subscription(self, sub):
        plan = sub.plan
        summary = self.owners.get((plan.owner_context_type, plan.owner_context_id))
        opens_from = services.renewal_open_from(sub, self.config)
        return {
            'id': str(sub.pk), 'status': sub.status, 'status_reason': sub.status_reason,
            'plan': {'id': str(plan.pk), 'name': plan.name,
                     'owner': _owner(self.request, summary, plan.owner_context_type, plan.owner_context_id)},
            'price': str(sub.price), 'currency': sub.currency, 'period': sub.period,
            'current_period_start': iso(sub.current_period_start), 'current_period_end': iso(sub.current_period_end),
            'has_access': services.has_access(sub, self.now),
            'renewal_open_from': iso(opens_from),
            'can_renew': services.renewal_block(sub, self.config, self.now) is None and sub.current_period_end is not None
                         and plan.is_active,
            'can_cancel': sub.status in ('ACTIVE', 'PAST_DUE'),
            'cancelled_at': iso(sub.cancelled_at), 'created_at': iso(sub.created_at),
            'charges': [self.charge(c) for c in self.charges.get(sub.pk, [])],
        }


def managed_subscribers(subscriptions):
    """Vue du propriétaire : nom d'affichage public seulement (aucun e-mail, téléphone ni identifiant de compte)."""
    subscriptions = list(subscriptions)
    summaries = identity_services.get_seller_summaries([(CONTEXT_USER, s.subscriber_id) for s in subscriptions])
    rows = []
    for sub in subscriptions:
        summary = summaries.get((CONTEXT_USER, sub.subscriber_id))
        rows.append({
            'id': str(sub.pk), 'status': sub.status,
            'subscriber': {'display_name': summary.display_name if summary else None},
            'current_period_end': iso(sub.current_period_end), 'since': iso(sub.activated_at),
        })
    return rows

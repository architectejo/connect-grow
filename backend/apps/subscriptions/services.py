"""Interface publique du domaine `subscriptions` : formules et abonnements aux services (CDC §3.11, SUB-001).

Règles tenues ici :
- une période n'est `PAID` (et l'abonnement `ACTIVE`) que par l'événement `payments.payment_succeeded` (webhook signé ou
  interrogation authentifiée du fournisseur), jamais par la réponse de l'interface (règle 7) ; le montant est relu
  contre le paiement (montant discordant : aucun effet) ;
- AUCUN prélèvement automatique : un renouvellement est un nouveau paiement demandé par l'abonné ; la commande
  `renew_subscriptions` envoie des rappels (événement de domaine, notification) et fait avancer les statuts d'après la
  date, sans jamais débiter ;
- états indépendants (règle 8) : formule, abonnement, période payée, paiement et remboursement ne se réécrivent jamais ;
- aucune commission (règle 6) ni portefeuille (règle 9) : le fournisseur reverse directement au bénéficiaire ;
- données personnelles par finalité (règle 10) : le propriétaire voit un nom d'affichage public, jamais un contact ;
- toute action sensible est journalisée (règle 12) ; écritures sous le verrou de ligne de la formule ou de l'abonnement ;
- autres domaines : uniquement leurs `services.py`.
"""
import calendar
import math
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.catalog import services as catalog_services
from apps.common.contexts import (
    CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER, DENY_RELATION, ContextDenied,
)
from apps.common.exception_handler import CodedAPIException
from apps.common.locking import lock_row
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.moderation.services import record_audit
from apps.payments import services as payment_services
from apps.platform_core.registry import PermanentEventError
from apps.platform_core.services import publish_event

from .models import PERIOD_MONTHS, Subscription, SubscriptionCharge, SubscriptionPlan, SubscriptionsSettings

PURPOSE_SUBSCRIPTION = 'subscription'
OWNER_TYPES = (CONTEXT_ORGANIZATION, CONTEXT_PROVIDER)
# Capacités d'`identity` réutilisées (propriétaire, administrateur, éditeur ; lecture : tous sauf MEMBER).
CAP_CREATE = 'offer.publish'
CAP_EDIT = 'offer.edit'
CAP_VIEW = 'offer.view_internal'
ORPHAN_CHARGE_MINUTES = 30
CHARGES_SHOWN = 12


def get_settings() -> SubscriptionsSettings:
    return SubscriptionsSettings.get_solo()


def _error(detail, code, status=409, **extra):
    return CodedAPIException(detail, code, status, extra=extra or None)


def _field_error(field, message):
    return CodedAPIException({field: [message]}, 'invalid', 400)


# --- Calendrier ------------------------------------------------------------------------------------------------

def add_months(moment, months):
    """`moment` + `months` mois calendaires ; le jour est ramené à la fin du mois si besoin (31 janvier + 1 mois)."""
    index = moment.month - 1 + months
    year, month = moment.year + index // 12, index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def period_end_from(start, period):
    return add_months(start, PERIOD_MONTHS[period])


# --- Lecture publique -------------------------------------------------------------------------------------------

def _public_owner(plan) -> bool:
    return identity_services.is_seller_context_public(plan.owner_context_type, plan.owner_context_id)


def public_plans(owner_type=None, owner_id=None):
    """Formules actives d'un propriétaire public. Sans propriétaire visé, rien : aucune vitrine globale en démo."""
    queryset = SubscriptionPlan.objects.filter(is_active=True)
    if not (owner_type and owner_id):
        return queryset.none()
    parsed = parse_uuid(owner_id)
    if owner_type not in OWNER_TYPES or parsed is None or not identity_services.is_seller_context_public(owner_type, parsed):
        return queryset.none()
    return queryset.filter(owner_context_type=owner_type, owner_context_id=parsed)


def get_public_plan(plan_id) -> SubscriptionPlan:
    plan = SubscriptionPlan.objects.filter(pk=plan_id, is_active=True).first()
    if plan is None or not _public_owner(plan):
        raise NotFound("Formule introuvable.")
    return plan


# --- Propriétaire : formules ------------------------------------------------------------------------------------

def ensure_owner_context(ctx):
    if ctx.type not in OWNER_TYPES:
        raise _error("Choisissez une organisation ou votre profil prestataire pour gérer des formules.",
                     'organizer_context_required', 403)
    return ctx


def get_managed_plan(user, plan_id, capability):
    """`(formule, contexte)` d'après le contexte DÉTENTEUR de la formule (jamais l'en-tête). 404 pour un tiers."""
    plan = SubscriptionPlan.objects.filter(pk=plan_id).first()
    if plan is None:
        raise NotFound("Formule introuvable.")
    try:
        ctx = identity_services.authorize_on(user, plan.owner_context_type, plan.owner_context_id, capability)
    except ContextDenied as exc:
        if exc.get_codes() == DENY_RELATION:
            raise NotFound("Formule introuvable.") from None
        raise
    return plan, ctx


def _locked_managed_plan(user, plan_id, capability):
    if not SubscriptionPlan.objects.filter(pk=plan_id).exists():
        raise NotFound("Formule introuvable.")
    lock_row(SubscriptionPlan, plan_id)
    return get_managed_plan(user, plan_id, capability)


def _audit(actor, action, target, owner, details=''):
    context = (owner.owner_context_type, owner.owner_context_id) if owner is not None else None
    record_audit(actor, action, target=target, details=details, context=context)


def _check_text(data, plan=None):
    def value(name):
        return data[name] if name in data else getattr(plan, name, '')

    if catalog_services.find_forbidden_keywords(f"{value('name')} {value('description')}"):
        raise _field_error('name', "Le contenu contient un terme interdit.")


def create_plan(user, ctx, data) -> SubscriptionPlan:
    ensure_owner_context(ctx)
    identity_services.authorize_on(user, ctx.type, ctx.id, CAP_CREATE)
    _check_text(data)
    if data['price'] <= 0:
        raise _field_error('price', "Le prix doit être positif.")
    if not identity_services.is_seller_context_public(ctx.type, ctx.id):
        raise _error("Le propriétaire n'est pas public : la formule ne peut pas être créée.", 'owner_not_public')
    with transaction.atomic():
        if SubscriptionPlan.objects.filter(
                owner_context_type=ctx.type, owner_context_id=ctx.id).count() >= get_settings().max_plans_per_owner:
            raise _error("Nombre maximal de formules atteint.", 'plan_limit_reached')
        plan = SubscriptionPlan.objects.create(
            owner_context_type=ctx.type, owner_context_id=ctx.id, created_by_id=user.pk, **data)
        identity_services.authorize_on(user, ctx.type, ctx.id, CAP_CREATE)  # refaite sous transaction
        _audit(user, 'SUBSCRIPTION_PLAN_CREATED', plan, plan, f'price={plan.price} {plan.currency}; period={plan.period}')
    return plan


def update_plan(user, plan_id, data) -> SubscriptionPlan:
    with transaction.atomic():
        plan, _ = _locked_managed_plan(user, plan_id, CAP_EDIT)
        changed = {k: v for k, v in data.items() if getattr(plan, k) != v}
        if not changed:
            return plan
        if {'price', 'currency', 'period'} & set(changed) and plan.subscriptions.exists():
            raise _error("Le prix, la devise et la périodicité ne changent plus après la première souscription.",
                         'plan_locked')
        if 'price' in changed and changed['price'] <= 0:
            raise _field_error('price', "Le prix doit être positif.")
        _check_text(changed, plan)
        if changed.get('is_active') and not _public_owner(plan):
            raise _error("Le propriétaire n'est pas public : la formule ne peut pas être activée.", 'owner_not_public')
        details = '; '.join(f'{k}: {getattr(plan, k)} -> {v}' for k, v in changed.items() if k not in ('name', 'description'))
        for name, value in changed.items():
            setattr(plan, name, value)
        plan.save()
        _audit(user, 'SUBSCRIPTION_PLAN_UPDATED', plan, plan, details)
    return plan


def plan_counts(plan_ids) -> dict:
    ids = list(plan_ids)
    rows = (Subscription.objects.filter(plan_id__in=ids, activated_at__isnull=False).values('plan_id')
            .annotate(total=Count('id'), live=Count('id', filter=Q(status=Subscription.ACTIVE))).order_by())
    found = {row['plan_id']: (row['total'], row['live']) for row in rows}
    locked = set(Subscription.objects.filter(plan_id__in=ids).values_list('plan_id', flat=True))
    return {pid: {'subscribers': found.get(pid, (0, 0))[0], 'active': found.get(pid, (0, 0))[1], 'locked': pid in locked}
            for pid in ids}


def find_plan(owner_type, owner_id, name):
    """Retrouve une formule par propriétaire et nom (données de démonstration idempotentes)."""
    return SubscriptionPlan.objects.filter(owner_context_type=owner_type, owner_context_id=owner_id, name=name).first()


def first_charge(subscription_id):
    """Première période d'un abonnement (celle de la souscription), ou `None`."""
    return SubscriptionCharge.objects.filter(subscription_id=subscription_id, sequence=1).first()


def managed_plans(owner_type, owner_id):
    return SubscriptionPlan.objects.filter(owner_context_type=owner_type, owner_context_id=owner_id)


def plan_subscribers(plan_id, status=None):
    """Abonnés ayant payé au moins une période (une souscription jamais payée n'est pas un abonné)."""
    queryset = Subscription.objects.filter(plan_id=plan_id, activated_at__isnull=False)
    if status:
        queryset = queryset.filter(status=status)
    return queryset.order_by('-created_at', 'id')


# --- Abonné : règles d'état -----------------------------------------------------------------------------------

def renewal_open_from(subscription, config=None):
    if subscription.current_period_end is None:
        return None
    return subscription.current_period_end - timedelta(days=(config or get_settings()).reminder_first_days)


def renewal_block(subscription, config=None, now=None):
    """Code qui interdit le renouvellement maintenant, ou `None` s'il est ouvert."""
    config, now = config or get_settings(), now or timezone.now()
    if subscription.status == Subscription.PAST_DUE:
        return None
    if subscription.status != Subscription.ACTIVE:
        return 'subscription_not_renewable'
    if renewal_open_from(subscription, config) > now:
        return 'renewal_not_open'
    return None


def has_access(subscription, now=None) -> bool:
    now = now or timezone.now()
    return (subscription.status in (Subscription.ACTIVE, Subscription.PAST_DUE, Subscription.CANCELLED)
            and subscription.current_period_end is not None and subscription.current_period_end > now)


# --- Abonné : souscription, renouvellement, résiliation ----------------------------------------------------------

@dataclass(frozen=True)
class SubscribeResult:
    subscription: Subscription
    created: bool


def _find_charge(user_id, key):
    return SubscriptionCharge.objects.filter(subscriber_id=user_id, idempotency_key=key).select_related(
        'subscription__plan').first()


def _replay(charge, user, expected, method, msisdn) -> SubscribeResult:
    """Même clé : même geste exigé (souscrire à la même formule, ou renouveler le même abonnement) ; retransmet au
    besoin, sans jamais créer un second paiement."""
    kind, target_id = expected
    matches = (charge.sequence == 1 and charge.subscription.plan_id == target_id) if kind == 'subscribe' else (
        charge.sequence > 1 and charge.subscription_id == target_id)
    if not matches:
        raise payment_services.IdempotencyConflict()
    if (charge.status == SubscriptionCharge.PENDING_PAYMENT and method
            and (charge.payment_id is None or payment_services.needs_submission(charge.payment_id))):
        _pay(charge, charge.subscription.plan, user, method, msisdn)
    return SubscribeResult(Subscription.objects.get(pk=charge.subscription_id), False)


def _pay(charge, plan, user, method, msisdn):
    result = payment_services.create_payment(
        idempotency_key=f'subscription:{charge.id}', payer_user_id=user.pk, payer_context_type=CONTEXT_USER,
        payer_context_id=user.pk, purpose_type=PURPOSE_SUBSCRIPTION, purpose_id=charge.id, item_amount=charge.amount,
        currency=charge.currency, method=method, msisdn=msisdn,
        # Reversement DIRECT au prestataire ou à l'organisation : la plateforme ne détient jamais les fonds.
        beneficiary_type=plan.owner_context_type, beneficiary_id=plan.owner_context_id,
    )
    SubscriptionCharge.objects.filter(pk=charge.pk, payment_id__isnull=True).update(
        payment_id=result.payment_id, updated_at=timezone.now())


def _ensure_enabled(config):
    if not config.subscriptions_enabled:
        raise _error("Les abonnements sont momentanément indisponibles.", 'subscriptions_disabled', 503)


def subscribe(*, user, plan_id, idempotency_key, method, msisdn='') -> SubscribeResult:
    """Souscrit à une formule et paie la première période. Le prix vient de la base. L'abonnement n'est actif qu'à la
    seule confirmation du fournisseur."""
    identity_services.authorize_on(user, CONTEXT_USER, user.pk, CAP_VIEW)  # garde de l'état du compte
    existing = _find_charge(user.pk, idempotency_key)
    if existing is not None:
        return _replay(existing, user, ('subscribe', plan_id), method, msisdn)

    config = get_settings()
    _ensure_enabled(config)
    plan = SubscriptionPlan.objects.filter(pk=plan_id).first()
    if plan is None:
        raise NotFound("Formule introuvable.")
    if not plan.is_active or not _public_owner(plan):
        raise _error("Cette formule n'est pas ouverte à la souscription.", 'plan_inactive')
    # Avant toute écriture : interrupteurs, fournisseur et reversement direct (règle 9).
    payment_services.precheck_payment(purpose_type=PURPOSE_SUBSCRIPTION, currency=plan.currency, method=method)

    with transaction.atomic():
        lock_row(SubscriptionPlan, plan.pk)
        existing = _find_charge(user.pk, idempotency_key)
        if existing is None:
            plan = SubscriptionPlan.objects.get(pk=plan.pk)
            if not plan.is_active:
                raise _error("Cette formule n'est pas ouverte à la souscription.", 'plan_inactive')
            if Subscription.objects.filter(
                    plan=plan, subscriber_id=user.pk, status__in=Subscription.LIVE_STATUSES).exists():
                raise _error("Vous avez déjà un abonnement en cours sur cette formule.", 'already_subscribed')
            subscription = Subscription.objects.create(
                plan=plan, subscriber_id=user.pk, price=plan.price, currency=plan.currency, period=plan.period)
            charge = SubscriptionCharge.objects.create(
                subscription=subscription, subscriber_id=user.pk, sequence=1, amount=plan.price, currency=plan.currency,
                idempotency_key=idempotency_key)
    if existing is not None:
        return _replay(existing, user, ('subscribe', plan_id), method, msisdn)
    _pay(charge, plan, user, method, msisdn)
    return SubscribeResult(Subscription.objects.get(pk=subscription.pk), True)


def renew(*, user, subscription_id, idempotency_key, method, msisdn='') -> SubscribeResult:
    """Demande le paiement de la période suivante : un NOUVEAU paiement, jamais un prélèvement automatique."""
    identity_services.authorize_on(user, CONTEXT_USER, user.pk, CAP_VIEW)
    existing = _find_charge(user.pk, idempotency_key)
    if existing is not None:
        return _replay(existing, user, ('renew', subscription_id), method, msisdn)

    config = get_settings()
    _ensure_enabled(config)
    subscription = Subscription.objects.filter(pk=subscription_id, subscriber_id=user.pk).select_related('plan').first()
    if subscription is None:
        raise NotFound("Abonnement introuvable.")
    plan = subscription.plan
    if not plan.is_active or not _public_owner(plan):
        raise _error("Cette formule n'est plus ouverte au renouvellement.", 'plan_inactive')
    payment_services.precheck_payment(purpose_type=PURPOSE_SUBSCRIPTION, currency=subscription.currency, method=method)

    with transaction.atomic():
        lock_row(Subscription, subscription.pk)
        existing = _find_charge(user.pk, idempotency_key)
        if existing is None:
            subscription = Subscription.objects.get(pk=subscription.pk)
            block = renewal_block(subscription, config)
            if block == 'renewal_not_open':
                raise _error("Le renouvellement n'est pas encore ouvert.", block,
                             renewal_open_from=renewal_open_from(subscription, config).isoformat())
            if block:
                raise _error("Cet abonnement ne peut pas être renouvelé.", block)
            if subscription.charges.filter(status=SubscriptionCharge.PENDING_PAYMENT).exists():
                raise _error("Un paiement de renouvellement est déjà en attente.", 'renewal_pending')
            sequence = (subscription.charges.aggregate(top=Max('sequence'))['top'] or 0) + 1
            charge = SubscriptionCharge.objects.create(
                subscription=subscription, subscriber_id=user.pk, sequence=sequence, amount=subscription.price,
                currency=subscription.currency, idempotency_key=idempotency_key)
    if existing is not None:
        return _replay(existing, user, ('renew', subscription_id), method, msisdn)
    _pay(charge, plan, user, method, msisdn)
    return SubscribeResult(Subscription.objects.get(pk=subscription.pk), True)


def cancel(user, subscription_id) -> Subscription:
    """Résiliation par l'abonné : plus aucun renouvellement ni rappel ; la période payée reste acquise."""
    identity_services.authorize_on(user, CONTEXT_USER, user.pk, CAP_VIEW)
    if not Subscription.objects.filter(pk=subscription_id, subscriber_id=user.pk).exists():
        raise NotFound("Abonnement introuvable.")
    with transaction.atomic():
        lock_row(Subscription, subscription_id)
        subscription = Subscription.objects.select_related('plan').get(pk=subscription_id)
        if subscription.status not in (Subscription.ACTIVE, Subscription.PAST_DUE):
            raise _error("Cet abonnement ne peut pas être résilié.", 'subscription_not_cancellable')
        subscription.status, subscription.status_reason = Subscription.CANCELLED, 'cancelled_by_subscriber'
        subscription.cancelled_at = timezone.now()
        subscription.save(update_fields=['status', 'status_reason', 'cancelled_at', 'updated_at'])
        _audit(user, 'SUBSCRIPTION_CANCELLED', subscription, None, f'plan={subscription.plan_id}')
    return subscription


# --- Abonnés aux événements de paiement (idempotents, filtrent `purpose_type`) ------------------------------------

def _load_charge(payload):
    charge_id = parse_uuid(payload.get('purpose_id'))
    charge = SubscriptionCharge.objects.filter(pk=charge_id).first() if charge_id else None
    if charge is None:
        raise PermanentEventError("période inconnue")
    return charge


def on_payment_succeeded(payload):
    if payload.get('purpose_type') != PURPOSE_SUBSCRIPTION:
        return
    charge = _load_charge(payload)
    payment = payment_services.get_payment(parse_uuid(payload.get('payment_id')))
    if (payment is None or payment.purpose_id != charge.id or payment.item_amount != charge.amount
            or payment.currency != charge.currency
            or Decimal(str(payload.get('total_amount'))) != payment.total_amount):
        # Paiement réussi, période non payée (montant discordant) : cas + remboursement à approuver. On ne lève pas :
        # l'exception annulerait ces écritures avec la transaction de l'abonné.
        return payment_services.flag_unserved(payment)
    with transaction.atomic():
        lock_row(Subscription, charge.subscription_id)
        charge = SubscriptionCharge.objects.get(pk=charge.pk)
        if charge.status in (SubscriptionCharge.PAID, SubscriptionCharge.REFUNDED):
            return  # rejeu : aucun second effet
        subscription = Subscription.objects.select_related('plan').get(pk=charge.subscription_id)
        now = timezone.now()
        early = bool(charge.sequence > 1 and subscription.current_period_end and subscription.current_period_end > now)
        start = subscription.current_period_end if early else now
        end = period_end_from(start, subscription.period)
        SubscriptionCharge.objects.filter(pk=charge.pk).update(
            status=SubscriptionCharge.PAID, status_reason='', payment_id=payment.id, period_start=start,
            period_end=end, paid_at=now, updated_at=now)
        first_activation = (subscription.status == Subscription.PENDING_PAYMENT
                            or (subscription.status == Subscription.CANCELLED
                                and subscription.status_reason in ('payment_closed', 'no_payment')))
        subscription.current_period_end = end
        if not early:
            subscription.current_period_start = start
        # Une résiliation par l'abonné le reste : la période payée est acquise, aucun renouvellement n'est réactivé.
        if subscription.status != Subscription.CANCELLED or first_activation:
            subscription.status, subscription.status_reason = Subscription.ACTIVE, ''
            subscription.reminded_first_at = subscription.reminded_second_at = None
        subscription.activated_at = subscription.activated_at or now
        subscription.save(update_fields=[
            'status', 'status_reason', 'current_period_start', 'current_period_end', 'activated_at',
            'reminded_first_at', 'reminded_second_at', 'updated_at'])
        _audit(None, 'SUBSCRIPTION_PERIOD_PAID', subscription, subscription.plan,
               f'sequence={charge.sequence}; amount={charge.amount} {charge.currency}')
        if first_activation:
            publish_event('subscriptions.subscription_activated', aggregate_type='subscription',
                          aggregate_id=subscription.id, payload={
                              'subscription_id': str(subscription.id), 'plan_id': str(subscription.plan_id)})


def on_payment_closed(payload):
    """Paiement échoué, expiré ou annulé : la période en attente est annulée (et l'abonnement s'il n'a jamais été payé)."""
    if payload.get('purpose_type') != PURPOSE_SUBSCRIPTION:
        return
    charge = _load_charge(payload)
    with transaction.atomic():
        lock_row(Subscription, charge.subscription_id)
        _cancel_pending_charge(charge.pk, 'payment_closed')


def _cancel_pending_charge(charge_id, reason):
    """Sous le verrou de l'abonnement. Renvoie vrai si la période en attente a été annulée."""
    charge = SubscriptionCharge.objects.get(pk=charge_id)
    if SubscriptionCharge.objects.filter(pk=charge.pk, status=SubscriptionCharge.PENDING_PAYMENT).update(
            status=SubscriptionCharge.CANCELLED, status_reason=reason, updated_at=timezone.now()) == 0:
        return False
    if charge.sequence == 1:
        Subscription.objects.filter(pk=charge.subscription_id, status=Subscription.PENDING_PAYMENT).update(
            status=Subscription.CANCELLED, status_reason=reason, updated_at=timezone.now())
    return True


def on_refund_changed(payload):
    """Remboursement TOTAL confirmé d'une période : elle ne compte plus ; si c'était la dernière payée, l'accès s'arrête."""
    if (payload.get('purpose_type') != PURPOSE_SUBSCRIPTION or payload.get('refund_status') != 'REFUNDED'
            or not payload.get('is_full')):
        return
    charge = _load_charge(payload)
    with transaction.atomic():
        lock_row(Subscription, charge.subscription_id)
        now = timezone.now()
        charge = SubscriptionCharge.objects.get(pk=charge.pk)
        if SubscriptionCharge.objects.filter(pk=charge.pk, status=SubscriptionCharge.PAID).update(
                status=SubscriptionCharge.REFUNDED, status_reason='refunded', updated_at=now) == 0:
            return
        subscription = Subscription.objects.select_related('plan').get(pk=charge.subscription_id)
        if charge.period_end and subscription.current_period_end == charge.period_end:
            subscription.current_period_end = min(charge.period_start, subscription.current_period_end)
            if subscription.status in (Subscription.ACTIVE, Subscription.PAST_DUE):
                subscription.status, subscription.status_reason = Subscription.CANCELLED, 'refunded'
                subscription.cancelled_at = subscription.cancelled_at or now
            subscription.save(update_fields=['status', 'status_reason', 'cancelled_at', 'current_period_end', 'updated_at'])
        _audit(None, 'SUBSCRIPTION_PERIOD_REFUNDED', subscription, subscription.plan, f'sequence={charge.sequence}')


# --- Échéances (commande cron) ----------------------------------------------------------------------------------

def run_due(now=None) -> dict:
    """Commande `renew_subscriptions`. Fait avancer les statuts d'après la date et envoie les rappels ; ne débite jamais.
    Rejouable : chaque transition est un compare-and-set sous verrou, chaque rappel est horodaté une seule fois."""
    now = now or timezone.now()
    config = get_settings()
    counts = {'past_due': 0, 'expired': 0, 'reminders': 0, 'cancelled_charges': 0}

    for pk in list(Subscription.objects.filter(
            status=Subscription.ACTIVE, current_period_end__lte=now).values_list('pk', flat=True)):
        with transaction.atomic():
            lock_row(Subscription, pk)
            moved = Subscription.objects.filter(
                pk=pk, status=Subscription.ACTIVE, current_period_end__lte=now,
            ).update(status=Subscription.PAST_DUE, status_reason='period_elapsed', updated_at=now)
            if moved:
                counts['past_due'] += 1
                _audit(None, 'SUBSCRIPTION_PAST_DUE', Subscription.objects.get(pk=pk), None)

    grace_cutoff = now - timedelta(days=config.grace_days)
    for pk in list(Subscription.objects.filter(
            status=Subscription.PAST_DUE, current_period_end__lte=grace_cutoff).values_list('pk', flat=True)):
        with transaction.atomic():
            lock_row(Subscription, pk)
            moved = Subscription.objects.filter(
                pk=pk, status=Subscription.PAST_DUE, current_period_end__lte=grace_cutoff,
            ).update(status=Subscription.EXPIRED, status_reason='grace_elapsed', updated_at=now)
            if moved:
                counts['expired'] += 1
                _audit(None, 'SUBSCRIPTION_EXPIRED', Subscription.objects.get(pk=pk), None)

    counts['reminders'] = _send_reminders(now, config)

    cutoff = now - timedelta(minutes=ORPHAN_CHARGE_MINUTES)
    for charge in list(SubscriptionCharge.objects.filter(
            status=SubscriptionCharge.PENDING_PAYMENT, payment_id__isnull=True, created_at__lte=cutoff)):
        payment = payment_services.find_payment_for_purpose(PURPOSE_SUBSCRIPTION, charge.id)
        if payment is not None:
            SubscriptionCharge.objects.filter(pk=charge.pk, payment_id__isnull=True).update(payment_id=payment.id)
            continue
        with transaction.atomic():
            lock_row(Subscription, charge.subscription_id)
            if SubscriptionCharge.objects.filter(
                    pk=charge.pk, status=SubscriptionCharge.PENDING_PAYMENT, payment_id__isnull=True).exists():
                counts['cancelled_charges'] += int(_cancel_pending_charge(charge.pk, 'no_payment'))
    return counts


def _send_reminders(now, config) -> int:
    sent = 0
    horizon = now + timedelta(days=config.reminder_first_days)
    for pk in list(Subscription.objects.filter(
            status=Subscription.ACTIVE, current_period_end__gt=now, current_period_end__lte=horizon,
    ).values_list('pk', flat=True)):
        with transaction.atomic():
            lock_row(Subscription, pk)
            subscription = Subscription.objects.get(pk=pk)
            end = subscription.current_period_end
            if subscription.status != Subscription.ACTIVE or end is None or end <= now or end > horizon:
                continue
            if subscription.charges.filter(status=SubscriptionCharge.PENDING_PAYMENT).exists():
                continue  # le renouvellement est déjà en cours de paiement
            second = end <= now + timedelta(days=config.reminder_second_days)
            if second and subscription.reminded_second_at is None:
                subscription.reminded_first_at = subscription.reminded_first_at or now
                subscription.reminded_second_at = now
            elif not second and subscription.reminded_first_at is None:
                subscription.reminded_first_at = now
            else:
                continue
            subscription.save(update_fields=['reminded_first_at', 'reminded_second_at', 'updated_at'])
            days_left = max(math.ceil((end - now).total_seconds() / 86400), 0)
            publish_event('subscriptions.renewal_reminder_due', aggregate_type='subscription',
                          aggregate_id=subscription.id, payload={
                              'subscription_id': str(subscription.id), 'subscriber_id': str(subscription.subscriber_id),
                              'days_left': days_left})
            sent += 1
    return sent


def reminder_info(payload):
    """`(abonné, formule, jours restants, abonnement)` pour la notification ; `None` si le rappel n'a plus lieu d'être ;
    erreur définitive si l'abonnement a disparu."""
    subscription = Subscription.objects.filter(
        pk=parse_uuid(payload.get('subscription_id'))).select_related('plan').first()
    if subscription is None:
        raise PermanentEventError("abonnement inconnu")
    if subscription.status != Subscription.ACTIVE:
        return None  # résilié ou expiré entre-temps : aucun rappel
    return subscription.subscriber_id, subscription.plan.name, int(payload.get('days_left') or 0), subscription.pk


# --- Lectures ---------------------------------------------------------------------------------------------------

def subscriptions_of(user_id, status=None):
    queryset = Subscription.objects.filter(subscriber_id=user_id).select_related('plan').order_by('-created_at', 'id')
    return queryset.filter(status=status) if status else queryset


def charges_of(subscription_ids):
    """`{abonnement: [périodes les plus récentes d'abord]}`, 12 au plus par abonnement."""
    grouped = {pk: [] for pk in subscription_ids}
    for charge in SubscriptionCharge.objects.filter(subscription_id__in=list(grouped)).order_by('-sequence'):
        rows = grouped[charge.subscription_id]
        if len(rows) < CHARGES_SHOWN:
            rows.append(charge)
    return grouped


# --- Registre d'obligations de fermeture d'organisation (ADR 0011 §6.4) -------------------------------------------

def open_closure_obligations(context_type, context_id) -> list:
    """Codes seulement, lecture seule : `subscriptions_active` tant qu'un abonnement vivant (en attente de paiement,
    actif ou en retard) dépend d'une formule de ce contexte."""
    live = Subscription.objects.filter(
        status__in=Subscription.LIVE_STATUSES, plan__owner_context_type=context_type, plan__owner_context_id=context_id)
    return ['subscriptions_active'] if live.exists() else []

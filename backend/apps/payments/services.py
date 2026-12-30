"""Interface publique du module `payments` (moteur générique, ADR 0009 §4 et §11).

Règles tenues ici :
- un paiement n'est SUCCESSFUL que par une notification signée du fournisseur (ou son interrogation
  authentifiée) : aucune route de l'API publique ne change un statut (règle 7) ;
- idempotence : clé `(payer_id, idempotency_key)` à la création, `(provider, provider_event_id)` aux webhooks ;
- états indépendants : un remboursement est un objet à part, le paiement d'origine n'est jamais réécrit (règle 8) ;
- chaque transition est une écriture sous verrou de ligne (`lock_row`, première instruction de la transaction)
  suivie d'un compare-and-set, avec une entrée au journal immuable et un événement de domaine (outbox) ;
- aucun appel au fournisseur sous transaction ouverte (hors tests, qui sont eux-mêmes enveloppés).
Les consommateurs (plans, promotions) n'importent que ce module et réagissent aux événements.
"""
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.common.exception_handler import CodedAPIException
from apps.common.locking import lock_row
from apps.common.utils import parse_uuid
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from . import staff_guard, states
from .models import (
    LedgerEntry, Payment, PaymentsSettings, ProviderEvent, PurposeSwitch, ReconciliationCase, ReconciliationRun, Refund,
)
from .providers import get_active_provider
from .providers.base import (
    ChargeRequest, InvalidPayload, InvalidSignature, ProviderError, ProviderRejected, ProviderTimeout, RefundRequest,
)


class PaymentsDisabled(CodedAPIException):
    def __init__(self, detail="Les paiements sont momentanément indisponibles."):
        super().__init__(detail, 'payments_disabled', 503)


class IdempotencyConflict(CodedAPIException):
    def __init__(self):
        super().__init__("Cette clé d'idempotence a déjà servi pour une demande différente.", 'idempotency_conflict', 409)


def get_settings() -> PaymentsSettings:
    return PaymentsSettings.get_solo()


@dataclass(frozen=True)
class PaymentResult:
    payment_id: uuid.UUID
    created: bool


# --- Contrôles préalables ---------------------------------------------------------------------------------

def precheck_payment(*, purpose_type, currency, method):
    """Sans aucun effet : interrupteurs, fournisseur configuré, devise et moyen acceptés. Renvoie le fournisseur."""
    if not get_settings().payments_enabled:
        raise PaymentsDisabled()
    switch = PurposeSwitch.objects.filter(purpose_type=purpose_type).first()
    if switch is None or not switch.enabled:
        raise PaymentsDisabled()
    provider = get_active_provider()
    if provider is None:
        raise PaymentsDisabled()
    if purpose_type in states.DIRECT_PAYOUT_PURPOSES and not provider.supports_merchant_payout:
        # Aucun encaissement pour le compte d'un tiers sans reversement direct par le fournisseur (règle 9).
        raise PaymentsDisabled()
    if currency not in states.CURRENCIES:
        raise CodedAPIException({'currency': ["Devise non acceptée."]}, 'invalid', 400)
    if method not in provider.accepted_methods:
        raise CodedAPIException({'payment': {'method': ["Moyen de paiement non accepté."]}}, 'invalid', 400)
    return provider


def _fingerprint(**parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _digits(msisdn) -> str:
    return ''.join(ch for ch in (msisdn or '') if ch.isdigit())


# --- Création idempotente ---------------------------------------------------------------------------------

def create_payment(
    *, idempotency_key, payer_user_id, payer_context_type, payer_context_id, purpose_type, purpose_id,
    item_amount, currency, method, msisdn='', beneficiary_type='platform', beneficiary_id=None,
) -> PaymentResult:
    """Crée (ou rejoue) une intention de paiement. Le montant vient du module appelant (serveur), jamais d'un
    navigateur. Le numéro n'est transmis qu'au fournisseur : seuls ses 4 derniers chiffres sont conservés."""
    item_amount = Decimal(item_amount).quantize(Decimal('0.01'))
    if item_amount <= 0:
        raise ValueError("Montant invalide.")
    provider = precheck_payment(purpose_type=purpose_type, currency=currency, method=method)
    if purpose_type in states.DIRECT_PAYOUT_PURPOSES and (beneficiary_id is None or beneficiary_type == 'platform'):
        raise ValueError("Bénéficiaire obligatoire pour un reversement direct.")
    settings_row = get_settings()
    fee = Decimal('0.00')  # frais du fournisseur seulement s'ils sont répercutés (aucun en démo) ; jamais un taux plateforme
    last4 = _digits(msisdn)[-4:]
    fingerprint = _fingerprint(
        purpose_type=purpose_type, purpose_id=purpose_id, amount=item_amount, currency=currency,
        context=(payer_context_type, payer_context_id), method=method, last4=last4,
        # Haché à clé secrète du numéro COMPLET : deux numéros finissant par les mêmes 4 chiffres ne se confondent plus,
        # et l'empreinte stockée ne permet pas de retrouver le numéro (HMAC, pas un simple SHA).
        msisdn_mac=salted_hmac('payments.msisdn', _digits(msisdn), algorithm='sha256').hexdigest() if msisdn else '',
    )
    created = False
    try:
        with transaction.atomic():
            payment = Payment.objects.create(
                idempotency_key=idempotency_key, request_fingerprint=fingerprint, payer_id=payer_user_id,
                payer_context_type=payer_context_type, payer_context_id=payer_context_id, purpose_type=purpose_type,
                purpose_id=purpose_id, beneficiary_type=beneficiary_type, beneficiary_id=beneficiary_id,
                item_amount=item_amount, provider_fee=fee, total_amount=item_amount + fee, currency=currency,
                method=method, msisdn_last4=last4, provider=provider.name,
                expires_at=timezone.now() + timedelta(minutes=settings_row.payment_window_minutes),
            )
            _ledger(payment, '', states.INITIATED, source='USER', reason='created')
            created = True
    except IntegrityError:
        payment = Payment.objects.filter(payer_id=payer_user_id, idempotency_key=idempotency_key).first()
        if payment is None:
            raise
        if payment.request_fingerprint != fingerprint:
            raise IdempotencyConflict() from None
    # Nouvelle tentative réseau : un paiement créé mais jamais transmis (coupure, délai) est retransmis avec la même
    # référence marchande, que le fournisseur déduplique : jamais de double débit.
    if payment.status == states.INITIATED and not payment.provider_reference:
        _submit_to_provider(payment, provider, msisdn)
    return PaymentResult(payment.id, created)


def _submit_to_provider(payment, provider, msisdn):
    request = ChargeRequest(
        merchant_reference=payment.public_reference, amount=payment.total_amount, currency=payment.currency,
        method=payment.method, msisdn=msisdn,
        beneficiary_reference=(f'{payment.beneficiary_type}:{payment.beneficiary_id}' if payment.beneficiary_id else ''),
    )
    try:
        result = provider.create_payment(request)
    except ProviderTimeout:
        # État distant INCONNU : jamais FAILED ni SUCCESSFUL supposé ; `expire_payments` interroge le fournisseur.
        Payment.objects.filter(pk=payment.pk, status=states.INITIATED).update(status_reason='provider_timeout')
        return
    except ProviderRejected:
        _move(payment.pk, states.FAILED, source='SYSTEM', reason='provider_rejected')
        return
    _move(payment.pk, states.PENDING, source='SYSTEM', reason='submitted', provider_reference=result.provider_reference)


def _ledger(payment, from_status, to_status, *, source, reason='', refund=None, provider_event=None, amount=None):
    return LedgerEntry.objects.create(
        entity_type='REFUND' if refund else 'PAYMENT', payment=payment, refund=refund, from_status=from_status,
        to_status=to_status, amount=amount if amount is not None else payment.total_amount, currency=payment.currency,
        source=source, reason_code=reason, provider_reference=payment.provider_reference or '',
        provider_event=provider_event,
    )


def _payload(payment, transition_id):
    return {
        'payment_id': str(payment.id), 'transition_id': str(transition_id), 'purpose_type': payment.purpose_type,
        'purpose_id': str(payment.purpose_id), 'payer_id': str(payment.payer_id),
        'payer_context_type': payment.payer_context_type, 'payer_context_id': str(payment.payer_context_id),
    }


# --- Transitions de paiement -------------------------------------------------------------------------------

def _move(payment_id, to_status, **kwargs):
    """Transition sous verrou. `lock_row` est la première instruction de la transaction. Renvoie (payment, applied)."""
    with transaction.atomic():
        lock_row(Payment, payment_id)
        payment = Payment.objects.get(pk=payment_id)
        return payment, _move_locked(payment, to_status, **kwargs)


def _move_locked(payment, to_status, *, source, reason='', provider_event=None, provider_reference=None):
    """Transition d'un paiement dont la ligne est DÉJÀ verrouillée. Compare-and-set sur l'état source."""
    if provider_reference and not payment.provider_reference:
        Payment.objects.filter(pk=payment.pk, provider_reference__isnull=True).update(provider_reference=provider_reference)
        payment.provider_reference = provider_reference
    from_status = payment.status
    if to_status not in states.PAYMENT_TRANSITIONS[from_status]:
        return False
    updates = {'status': to_status, 'status_reason': reason}
    if to_status == states.SUCCESSFUL:
        updates['confirmed_at'] = timezone.now()
    if Payment.objects.filter(pk=payment.pk, status=from_status).update(**updates) == 0:
        return False  # quelqu'un a déjà transitionné
    for name, value in updates.items():
        setattr(payment, name, value)
    entry = _ledger(payment, from_status, to_status, source=source, reason=reason, provider_event=provider_event)
    payload = _payload(payment, entry.id)
    if to_status == states.PENDING:
        publish_event('payments.payment_pending', aggregate_type='payment', aggregate_id=payment.id, payload=payload)
    elif to_status == states.SUCCESSFUL:
        publish_event('payments.payment_succeeded', aggregate_type='payment', aggregate_id=payment.id, payload={
            **payload, 'item_amount': str(payment.item_amount), 'total_amount': str(payment.total_amount),
            'currency': payment.currency, 'confirmed_at': payment.confirmed_at.isoformat(), 'source': source,
        })
    elif to_status in (states.FAILED, states.EXPIRED, states.CANCELLED):
        publish_event('payments.payment_closed', aggregate_type='payment', aggregate_id=payment.id, payload={
            **payload, 'final_status': to_status, 'reason_code': reason,
        })
    return True


def _open_case(case_type, *, payment=None, refund=None, dedup_key, detail='', run=None):
    case, created = ReconciliationCase.objects.get_or_create(
        dedup_key=dedup_key[:120],
        defaults={'case_type': case_type, 'payment': payment, 'refund': refund, 'detail_code': detail[:40], 'run': run},
    )
    if created and payment is not None:
        publish_event('payments.payment_flagged', aggregate_type='payment', aggregate_id=payment.id, payload={
            'payment_id': str(payment.id), 'transition_id': str(case.id), 'case_type': case_type,
        })
    return case, created


def apply_provider_outcome(payment_id, outcome, *, amount, currency, source, provider_event=None, provider_reference=''):
    """Applique un résultat CONFIRMÉ par le fournisseur (webhook vérifié, interrogation ou relevé authentifié).
    Renvoie `applied`, `duplicate` ou `flagged`. Sous verrou de ligne ; ne lève pas sur un doublon."""
    with transaction.atomic():
        lock_row(Payment, payment_id)
        payment = Payment.objects.get(pk=payment_id)
        status = payment.status
        if outcome == 'SUCCESS':
            if status == states.SUCCESSFUL:
                return 'duplicate'
            if amount is None or Decimal(amount) != payment.total_amount or currency != payment.currency:
                _move_locked(payment, states.RECONCILIATION_REQUIRED, source=source, reason='amount_mismatch',
                             provider_event=provider_event)
                _open_case('AMOUNT_MISMATCH', payment=payment, dedup_key=f'AMOUNT_MISMATCH:{payment.id}', detail='amount_mismatch')
                return 'flagged'
            if status in (states.FAILED, states.EXPIRED, states.CANCELLED):
                _move_locked(payment, states.RECONCILIATION_REQUIRED, source=source, reason='late_success',
                             provider_event=provider_event)
                _open_case('INCOHERENT_EVENT', payment=payment, dedup_key=f'LATE_SUCCESS:{payment.id}', detail='late_success')
                return 'flagged'
            moved = _move_locked(payment, states.SUCCESSFUL, source=source, provider_event=provider_event,
                                 provider_reference=provider_reference)
            return 'applied' if moved else 'duplicate'
        # outcome FAILED
        if status == states.SUCCESSFUL:
            _open_case('INCOHERENT_EVENT', payment=payment, dedup_key=f'FAILED_AFTER_SUCCESS:{payment.id}',
                       detail='failed_after_success')
            return 'flagged'
        if status in (states.FAILED, states.EXPIRED, states.CANCELLED):
            return 'duplicate'
        moved = _move_locked(payment, states.FAILED, source=source, reason='provider_failed', provider_event=provider_event)
        return 'applied' if moved else 'duplicate'


def cancel_payment(payment_id, actor_user_id):
    """Annule un paiement JAMAIS transmis au fournisseur. Après un délai dépassé, la demande a peut-être abouti chez
    lui : état inconnu, donc pas d'annulation (l'utilisateur ne doit pas payer une seconde fois)."""
    with transaction.atomic():
        lock_row(Payment, payment_id)
        payment = Payment.objects.get(pk=payment_id)
        if (payment.status != states.INITIATED or payment.provider_reference
                or payment.status_reason == 'provider_timeout'
                or not _move_locked(payment, states.CANCELLED, source='USER', reason='cancelled')):
            raise CodedAPIException("Ce paiement ne peut plus être annulé.", 'payment_not_cancellable', 409)
    return payment


def flag_unserved_payment(payment_id, detail='amount_mismatch'):
    """Paiement SUCCESSFUL pour lequel le module métier n'a rendu aucun service (montant ou objet discordant) :
    ouvre un cas de rapprochement ET une demande de remboursement du solde (REQUESTED : jamais remboursée sans
    approbation du personnel). Idempotent. À appeler sans lever d'exception ensuite."""
    with transaction.atomic():
        lock_row(Payment, payment_id)
        payment = Payment.objects.get(pk=payment_id)
        _open_case('INCOHERENT_EVENT', payment=payment, dedup_key=f'UNSERVED:{payment.id}', detail=detail)
        record_audit(None, 'PAYMENT_UNSERVED_FLAGGED', target=payment, details=f'detail={detail}')
    return open_refund_request(payment_id, reason_code='service_not_rendered', idempotency_key=f'unserved:{payment_id}')


def flag_unserved(payment, detail='amount_mismatch'):
    """Point d'entrée des abonnés : `payment` est None (introuvable) -> rien à signaler, erreur permanente."""
    from apps.platform_core.registry import PermanentEventError

    if payment is None:
        raise PermanentEventError("paiement inconnu")
    return flag_unserved_payment(payment.id, detail)


def flag_for_review(payment_id, case_type, detail) -> bool:
    """Paiement confirmé que le personnel doit examiner : ouvre un cas, sans demande ni exécution de remboursement.
    Idempotent : vrai seulement à l'ouverture."""
    with transaction.atomic():
        payment = Payment.objects.get(pk=payment_id)
        _, created = _open_case(case_type, payment=payment, dedup_key=f'{case_type}:{payment.id}', detail=detail)
        if created:
            record_audit(None, 'PAYMENT_REVIEW_FLAGGED', target=payment, details=f'detail={detail}')
    return created


def needs_submission(payment_id) -> bool:
    """Vrai si le paiement n'a pas (ou peut-être pas) atteint le fournisseur : un rejeu de la même clé le retransmet
    avec la même référence marchande."""
    return Payment.objects.filter(pk=payment_id, status=states.INITIATED, provider_reference__isnull=True).exists()


def find_payment_for_purpose(purpose_type, purpose_id):
    return Payment.objects.filter(purpose_type=purpose_type, purpose_id=purpose_id).order_by('-created_at').first()


def get_payment(payment_id):
    return Payment.objects.filter(pk=payment_id).first()


def get_payments_by_ids(ids):
    return {p.id: p for p in Payment.objects.filter(pk__in=list(ids))}


def has_open_payments(user_id) -> bool:
    return Payment.objects.filter(
        payer_id=user_id, status__in=(*states.OPEN_STATUSES, states.RECONCILIATION_REQUIRED),
    ).exists()


# --- Webhook -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class WebhookResult:
    http_status: int
    body: dict


@dataclass(frozen=True)
class _Target:
    payment_id: uuid.UUID
    refund_id: uuid.UUID = None


WEBHOOK_FAILURE_LIMIT = 30  # échecs de signature par adresse (/64 en IPv6) et par fenêtre
WEBHOOK_FAILURE_WINDOW = 600
WEBHOOK_AUDIT_EVERY = 50  # un rejet isolé est journalisé ; ensuite une ligne agrégée tous les N rejets


def _webhook_failure_count(client_ident) -> int:
    """Compte un échec de signature dans le cache PARTAGÉ (jamais les appels valides : un appel signé n'est pas limité)."""
    from django.core.cache import caches

    shared = caches['shared']
    key = f'webhook-fail:{client_ident or "unknown"}'
    shared.add(key, 0, WEBHOOK_FAILURE_WINDOW)
    try:
        return shared.incr(key)
    except ValueError:
        return 1


def handle_webhook(provider_name, raw_body: bytes, headers, client_ident='') -> WebhookResult:
    """Chaîne : fournisseur actif -> signature (temps constant, fenêtre) -> lecture -> verrou -> insertion idempotente
    de l'événement -> transition. Un rejet ne modifie aucun état et n'est jamais stocké (D14)."""
    provider = get_active_provider()
    if provider is None or provider.name != provider_name:
        return WebhookResult(404, {'detail': "Introuvable.", 'code': 'not_found'})
    try:
        provider.verify_signature(raw_body, headers, get_settings().webhook_tolerance_seconds)
    except InvalidSignature as exc:
        failures = _webhook_failure_count(client_ident)
        if failures == 1 or failures % WEBHOOK_AUDIT_EVERY == 0:  # agrégé : un flot de rejets ne noie pas le journal
            record_audit(None, 'WEBHOOK_REJECTED',
                         details=f'provider={provider.name}; reason={exc.reason}; failures_in_window={failures}')
        if failures > WEBHOOK_FAILURE_LIMIT:
            return WebhookResult(429, {'detail': "Trop de tentatives.", 'code': 'throttled'})
        return WebhookResult(401, {'detail': "Signature invalide.", 'code': 'invalid_signature'})
    try:
        event = provider.parse_event(raw_body)
    except InvalidPayload:
        return WebhookResult(400, {'detail': "Corps illisible.", 'code': 'invalid_payload'})

    target = _find_target(event)
    if target is None:
        with transaction.atomic():
            stored = _insert_event(provider.name, event)
            if stored is None:
                return WebhookResult(200, {'status': 'duplicate'})
            stored.outcome = 'UNKNOWN_REFERENCE'
            stored.save(update_fields=['outcome', 'updated_at'])
            ReconciliationCase.objects.get_or_create(
                dedup_key=f'UNKNOWN_REFERENCE:{event.event_id}'[:120],
                defaults={'case_type': 'UNKNOWN_PROVIDER_PAYMENT', 'detail_code': 'unknown_reference'},
            )
        return WebhookResult(200, {'status': 'unknown_reference'})
    with transaction.atomic():
        lock_row(Payment, target.payment_id)  # première instruction : le paiement lié est la ressource contestée
        stored = _insert_event(provider.name, event)
        if stored is None:
            return WebhookResult(200, {'status': 'duplicate'})
        if event.kind == ProviderEvent.KIND_PAYMENT:
            result = apply_provider_outcome(
                target.payment_id, event.outcome, amount=event.amount, currency=event.currency, source='WEBHOOK',
                provider_event=stored, provider_reference=event.provider_reference,
            )
        else:
            result = _apply_refund_event(target.refund_id, event, stored)
        stored.payment_id, stored.refund_id = target.payment_id, target.refund_id
        stored.outcome = {'applied': 'APPLIED', 'duplicate': 'DUPLICATE_STATE', 'flagged': 'MISMATCH'}[result]
        stored.save(update_fields=['outcome', 'payment', 'refund', 'updated_at'])
    return WebhookResult(200, {'status': result})


def _find_target(event):
    if event.kind == ProviderEvent.KIND_PAYMENT:
        payment = Payment.objects.filter(public_reference=event.merchant_reference).first() if event.merchant_reference else None
        if payment is None and event.provider_reference:
            payment = Payment.objects.filter(provider_reference=event.provider_reference).first()
        return _Target(payment.id) if payment else None
    refund = Refund.objects.filter(public_reference=event.merchant_reference).first() if event.merchant_reference else None
    return _Target(refund.payment_id, refund.id) if refund else None


def _insert_event(provider_name, event):
    try:
        with transaction.atomic():
            return ProviderEvent.objects.create(
                provider=provider_name, provider_event_id=event.event_id, kind=event.kind,
                merchant_reference=event.merchant_reference, provider_reference=event.provider_reference,
                payload=event.payload,
            )
    except IntegrityError:
        return None


# --- Expiration / interrogation du fournisseur ---------------------------------------------------------------

def expire_due_payments(now=None) -> dict:
    """Paiements ouverts dont la fenêtre est échue : interroge le fournisseur (jamais d'EXPIRED sans réponse).
    Succès confirmé = même chemin que le webhook ; échec ou inconnu = EXPIRED ; injoignable = RECONCILIATION_REQUIRED."""
    now = now or timezone.now()
    provider = get_active_provider()
    counts = {'confirmed': 0, 'expired': 0, 'flagged': 0, 'skipped': 0}
    if provider is None:
        return counts
    due = Q(status__in=states.OPEN_STATUSES) | Q(status=states.RECONCILIATION_REQUIRED, status_reason='provider_unreachable')
    for payment in Payment.objects.filter(due, expires_at__lte=now, provider=provider.name):
        try:
            remote = provider.fetch_status(payment.public_reference)
        except ProviderError:
            moved_payment, _ = _move(payment.pk, states.RECONCILIATION_REQUIRED, source='EXPIRATION',
                                     reason='provider_unreachable')
            _open_case('MISSING_WEBHOOK', payment=moved_payment, dedup_key=f'UNREACHABLE:{payment.id}',
                       detail='provider_unreachable')
            counts['flagged'] += 1
            continue
        if remote.status == 'SUCCESS':
            result = apply_provider_outcome(
                payment.pk, 'SUCCESS', amount=remote.amount, currency=remote.currency, source='RECONCILIATION',
                provider_reference=remote.provider_reference,
            )
            counts['confirmed' if result == 'applied' else 'flagged'] += 1
        elif remote.status == 'PENDING':
            counts['skipped'] += 1
        else:
            _, moved = _move(payment.pk, states.EXPIRED, source='EXPIRATION', reason='window_elapsed')
            counts['expired' if moved else 'skipped'] += 1
    return counts


# --- Remboursements (objet distinct) ------------------------------------------------------------------------------

_CENT = Decimal('0.01')


def _cumulative(payment, statuses=states.REFUND_COUNTED) -> Decimal:
    """Somme des remboursements de `payment` dans `statuses`, toujours à deux décimales : sur SQLite, `Sum` n'est pas
    arrondi (« 4 » pour 4.00, « 0.300000000000000 » pour 0.10 + 0.20) là où MySQL rendrait « 4.00 » et « 0.30 ». Le
    payload de `payments.refund_changed` et le montant d'`open_refund_request` ne dépendent ainsi pas de la base."""
    total = Refund.objects.filter(payment=payment, status__in=statuses).aggregate(total=Sum('amount'))['total']
    return (total or Decimal('0')).quantize(_CENT)


def _refund_payload(refund, payment, entry_id):
    cumulative = _cumulative(payment, (states.R_REFUNDED,))  # confirmés seulement : une demande ne rembourse rien
    return {
        'refund_id': str(refund.id), 'transition_id': str(entry_id), 'payment_id': str(payment.id),
        'purpose_type': payment.purpose_type, 'purpose_id': str(payment.purpose_id), 'payer_id': str(payment.payer_id),
        'payer_context_type': payment.payer_context_type, 'payer_context_id': str(payment.payer_context_id),
        'amount': str(refund.amount), 'currency': refund.currency, 'refund_status': refund.status,
        'payment_total': str(payment.total_amount), 'cumulative_refunded': str(cumulative),
        'is_full': cumulative >= payment.total_amount,
    }


def _refund_move(refund, payment, to_status, *, source, reason='', provider_event=None, **fields):
    """Transition de remboursement (compare-and-set). Le paiement n'est jamais modifié."""
    from_status = refund.status
    if to_status not in states.REFUND_TRANSITIONS[from_status]:
        return False
    if Refund.objects.filter(pk=refund.pk, status=from_status).update(status=to_status, **fields) == 0:
        return False
    refund.status = to_status
    for name, value in fields.items():
        setattr(refund, name, value)
    entry = _ledger(payment, from_status, to_status, source=source, reason=reason, refund=refund,
                    provider_event=provider_event, amount=refund.amount)
    if to_status in (states.R_SUBMITTED, states.R_REFUNDED, states.R_FAILED):
        publish_event('payments.refund_changed', aggregate_type='refund', aggregate_id=refund.id,
                      payload=_refund_payload(refund, payment, entry.id))
    return True


def _locked_payment_or_404(payment_id):
    if not Payment.objects.filter(pk=payment_id).exists():
        raise CodedAPIException("Paiement introuvable.", 'not_found', 404)
    lock_row(Payment, payment_id)
    return Payment.objects.get(pk=payment_id)


def _refund_or_404(refund_id):
    refund = Refund.objects.filter(pk=refund_id).first()
    if refund is None:
        raise CodedAPIException("Remboursement introuvable.", 'not_found', 404)
    return refund


def ensure_finance_staff(actor):
    if actor is None or not actor.is_active or not actor.has_perm('payments.change_refund'):
        raise CodedAPIException("Action réservée au personnel financier.", 'DENY_PERMISSION', 403)
    if not staff_guard.second_factor_ok(actor):
        raise CodedAPIException("Seconde authentification requise.", 'second_factor_required', 403)


def request_refund(payment_id, amount, reason_code, notes='', *, source, requested_by_id, idempotency_key, actor=None):
    """Crée un remboursement (REQUESTED). Plafond cumulé sous verrou de la ligne du paiement. Source STAFF :
    droit `payments.change_refund` + seconde authentification. Source SYSTEM : un module le demande (approuvé d'office)."""
    amount = Decimal(amount).quantize(Decimal('0.01'))
    if source == Refund.SOURCE_STAFF:
        ensure_finance_staff(actor)
    with transaction.atomic():
        payment = _locked_payment_or_404(payment_id)
        existing = Refund.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            if existing.payment_id != payment.id or existing.amount != amount:
                raise IdempotencyConflict()
            refund, replay = existing, True
        elif payment.status != states.SUCCESSFUL:
            raise CodedAPIException("Seul un paiement réussi peut être remboursé.", 'payment_not_refundable', 409)
        elif amount <= 0 or _cumulative(payment) + amount > payment.total_amount:
            raise CodedAPIException("Le montant dépasse le total remboursable.", 'refund_exceeds_payment', 409)
        else:
            refund, replay = Refund.objects.create(
                payment=payment, amount=amount, currency=payment.currency, reason_code=reason_code[:30],
                notes=notes[:1000], source=source, requested_by_id=requested_by_id, idempotency_key=idempotency_key,
            ), False
            _ledger(payment, '', states.R_REQUESTED, source=source, reason=reason_code[:40], refund=refund, amount=amount)
            record_audit(actor, 'REFUND_REQUESTED', target=refund, details=f'source={source}; reason={reason_code[:30]}')
    if replay and not (source == Refund.SOURCE_SYSTEM and refund.status == states.R_REQUESTED):
        return refund
    if source == Refund.SOURCE_SYSTEM:
        return _approve_and_submit(refund.pk, approved_by_id=None, source='SYSTEM', actor=None)
    return refund


def open_refund_request(payment_id, *, reason_code, idempotency_key, requested_by_id=None):
    """OUVRE une demande de remboursement du solde remboursable, sans rien rembourser : elle reste `REQUESTED`
    jusqu'à l'approbation du personnel financier (`approve_refund`). Idempotente par clé. Renvoie None si le paiement
    n'est pas réussi ou n'a plus rien à rembourser."""
    with transaction.atomic():
        lock_row(Payment, payment_id)
        payment = Payment.objects.get(pk=payment_id)
        existing = Refund.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return existing
        amount = payment.total_amount - _cumulative(payment)
        if payment.status != states.SUCCESSFUL or amount <= 0:
            return None
        refund = Refund.objects.create(
            payment=payment, amount=amount, currency=payment.currency, reason_code=reason_code[:30],
            source=Refund.SOURCE_MODULE, requested_by_id=requested_by_id, idempotency_key=idempotency_key,
        )
        _ledger(payment, '', states.R_REQUESTED, source=Refund.SOURCE_MODULE, reason=reason_code[:40], refund=refund,
                amount=amount)
        record_audit(None, 'REFUND_REQUESTED', target=refund,
                     details=f'source={Refund.SOURCE_MODULE}; reason={reason_code[:30]}')
    return refund


def _money_str(value) -> str:
    """Montant en chaîne décimale à deux décimales, comme `money_field` (« 5.00 », jamais « 5 » ni « 5E+0 »)."""
    return str(Decimal(value).quantize(_CENT))


_SUMMARY_PAYMENT_FIELDS = ('id', 'status', 'currency', 'total_amount')
_SUMMARY_REFUND_FIELDS = ('payment_id', 'public_reference', 'status', 'amount', 'currency', 'created_at', 'refunded_at')


def _refund_summary(payment, rows) -> dict:
    """Résumé d'un paiement (`values(*_SUMMARY_PAYMENT_FIELDS)`) et de ses remboursements, déjà triés."""
    is_paid = payment['status'] == states.SUCCESSFUL
    paid = payment['total_amount'] if is_paid else Decimal('0.00')
    refunded = sum((r['amount'] for r in rows if r['status'] == states.R_REFUNDED), Decimal('0.00'))
    pending = sum((r['amount'] for r in rows if r['status'] in states.REFUND_PENDING), Decimal('0.00'))
    if refunded <= 0:
        scope = 'none'
    elif refunded >= paid:
        scope = 'total'
    else:
        scope = 'partial'
    return {
        'payment_id': str(payment['id']),
        'currency': payment['currency'],
        'is_paid': is_paid,
        'paid_amount': _money_str(paid),
        'refunded_amount': _money_str(refunded),
        'pending_amount': _money_str(pending),
        'scope': scope,
        'latest_status': rows[0]['status'] if rows else None,
        'refunds': [
            {
                'reference': r['public_reference'], 'status': r['status'], 'amount': _money_str(r['amount']),
                'currency': r['currency'], 'created_at': r['created_at'], 'refunded_at': r['refunded_at'],
            }
            for r in rows
        ],
    }


def get_refund_summary(payment_id) -> dict | None:
    """Résumé des remboursements d'un paiement, pour l'affichage par un autre module (ECA-05-P).

    Lecture seule : aucune écriture, aucun verrou, aucun événement. Deux requêtes au plus (le paiement, puis ses
    remboursements), quel que soit le nombre de remboursements ; une seule si le paiement est inconnu, aucune si
    l'identifiant est mal formé. Plusieurs paiements : `get_refund_summaries` (deux requêtes au total).

    Renvoie `None` si le paiement n'existe pas ou si l'identifiant est mal formé (aucune exception).

    Aucune donnée personnelle ni interne : ni motif (`reason_code`), ni notes, ni demandeur, ni approbateur, ni
    référence fournisseur, ni numéro de téléphone.

    Forme :
        {
          "payment_id": "<uuid>",                # forme canonique (minuscules, avec tirets)
          "currency": "USD" | "CDF",             # devise du paiement
          "is_paid": True | False,               # vrai seulement si le paiement est SUCCESSFUL (règle 7)
          "paid_amount": "12.00",                # si is_paid : `Payment.total_amount`, le montant remboursable
                                                 # (plafond cumulé) ; sinon "0.00" (rien n'a été encaissé)
          "refunded_amount": "5.00",             # somme des remboursements REFUNDED (confirmés par le fournisseur)
          "pending_amount": "0.00",              # somme des remboursements REQUESTED, APPROVED ou SUBMITTED
          "scope": "none" | "partial" | "total", # none si refunded_amount == 0 ; total si refunded_amount >= paid_amount
          "latest_status": "<statut>" | None,    # statut du premier élément de `refunds`, None s'il n'y en a pas
          "refunds": [                           # du plus récent au plus ancien (voir « Ordre »)
            {"reference": "RFD-...", "status": "...", "amount": "5.00", "currency": "USD",
             "created_at": <datetime>, "refunded_at": <datetime> | None},
          ],
        }

    `is_paid` suit le statut courant du paiement : faux tant qu'il est INITIATED ou PENDING, et s'il est FAILED,
    EXPIRED, CANCELLED ou RECONCILIATION_REQUIRED (à vérifier : il peut encore devenir SUCCESSFUL). Un remboursement
    ne se crée que sur un paiement SUCCESSFUL, statut final (`request_refund`, `open_refund_request`) : pour un
    paiement non abouti, `refunds` est donc vide et `scope` vaut "none".

    Ordre : `created_at` décroissant puis, à `created_at` égal, identifiant décroissant. Entre deux remboursements
    créés au même instant, l'ordre (et donc `latest_status`) est arbitraire mais stable d'un appel à l'autre.

    Montants : chaînes décimales à deux décimales. Dates : `datetime` avec fuseau, comme `serializers.refund_dict`
    (la sérialisation JSON revient à la vue appelante). Un remboursement FAILED, REJECTED ou CANCELLED figure dans
    `refunds` mais ne compte dans aucun montant. Seul REFUNDED vaut remboursement effectué (règle 7) ; le résumé ne
    dit rien de la validité de l'objet payé (règle 8 : c'est au module propriétaire d'en décider).
    """
    pk = parse_uuid(payment_id)
    if pk is None:
        return None
    return get_refund_summaries((pk,)).get(str(pk))


def get_refund_summaries(payment_ids) -> dict[str, dict]:
    """Résumés des remboursements de plusieurs paiements (ECA-05-P), par exemple pour une page de billets.

    `payment_ids` : collection d'identifiants (UUID ou chaînes). Une chaîne, des octets ou un UUID passés seuls sont
    refusés (`TypeError`, erreur de programmation) : pour un seul paiement, `get_refund_summary`.

    Renvoie `{"<payment_id canonique>": <résumé>}`, chaque résumé ayant exactement la forme de `get_refund_summary`.
    Les identifiants mal formés ou inconnus sont absents du résultat (aucune exception) ; un même UUID sous plusieurs
    écritures n'y figure qu'une fois. L'ordre des clés n'a pas de sens.

    Lecture seule : deux requêtes au total quel que soit le nombre de paiements et de remboursements (les paiements,
    puis tous leurs remboursements) ; une seule si aucun paiement n'est connu, aucune si aucun identifiant n'est bien
    formé. Pensé pour une page de résultats (quelques centaines d'identifiants au plus) : la liste part en une seule
    clause `IN`.
    """
    if isinstance(payment_ids, (str, bytes, uuid.UUID)):
        raise TypeError("get_refund_summaries attend une collection d'identifiants ; get_refund_summary pour un seul.")
    pks = {pk for pk in map(parse_uuid, payment_ids) if pk is not None}
    if not pks:
        return {}
    payments = list(Payment.objects.filter(pk__in=pks).values(*_SUMMARY_PAYMENT_FIELDS))
    if not payments:
        return {}
    rows_by_payment = {payment['id']: [] for payment in payments}
    refunds = (
        Refund.objects.filter(payment_id__in=list(rows_by_payment)).order_by('-created_at', '-id')
        .values(*_SUMMARY_REFUND_FIELDS)
    )
    for row in refunds:
        rows_by_payment[row['payment_id']].append(row)
    return {str(payment['id']): _refund_summary(payment, rows_by_payment[payment['id']]) for payment in payments}


def set_purpose_enabled(purpose_type, enabled, actor=None):
    """Interrupteur d'un type d'objet payé. Journalisé (règle 12). N'ouvre rien si le fournisseur ne sait pas
    reverser directement (contrôle de `precheck_payment`)."""
    if purpose_type not in states.PURPOSES:
        raise ValueError("Type d'objet payé inconnu.")
    switch, created = PurposeSwitch.objects.get_or_create(purpose_type=purpose_type, defaults={'enabled': enabled})
    if not created and switch.enabled == enabled:
        return switch
    switch.enabled = enabled
    switch.save(update_fields=['enabled', 'updated_at'])
    record_audit(actor, 'SETTINGS_CHANGED', target=switch, details=f'purpose={purpose_type}; enabled={enabled}')
    return switch


def approve_refund(refund_id, actor):
    """Approuve puis soumet. Quatre yeux (réglage) : l'approbateur n'est pas le demandeur. Action journalisée."""
    ensure_finance_staff(actor)
    refund = _refund_or_404(refund_id)
    if get_settings().refund_four_eyes and refund.requested_by_id == actor.pk:
        raise CodedAPIException("Un remboursement doit être approuvé par une autre personne.", 'four_eyes_required', 403)
    return _approve_and_submit(refund_id, approved_by_id=actor.pk, source='STAFF', actor=actor)


def _approve_and_submit(refund_id, *, approved_by_id, source, actor):
    with transaction.atomic():
        payment_id = Refund.objects.values_list('payment_id', flat=True).get(pk=refund_id)
        lock_row(Payment, payment_id)
        refund = Refund.objects.select_related('payment').get(pk=refund_id)
        payment = refund.payment
        if refund.status != states.R_REQUESTED:
            return refund
        if _cumulative(payment) > payment.total_amount:  # recontrôle du plafond à l'approbation (le montant est déjà compté)
            raise CodedAPIException("Le montant dépasse le total remboursable.", 'refund_exceeds_payment', 409)
        _refund_move(refund, payment, states.R_APPROVED, source=source, reason='approved',
                     approved_by_id=approved_by_id, approved_at=timezone.now())
        record_audit(actor, 'REFUND_APPROVED', target=refund, details=f'source={source}')
    return submit_refund(refund_id)


def submit_refund(refund_id):
    """Soumet au fournisseur (hors transaction), idempotent par référence marchande de remboursement."""
    refund = Refund.objects.select_related('payment').get(pk=refund_id)
    if refund.status != states.R_APPROVED:
        return refund
    payment, provider = refund.payment, get_active_provider()
    if provider is None:
        return refund  # reste APPROVED : repris par `poll_refunds`
    try:
        reference = provider.create_refund(RefundRequest(
            merchant_reference=refund.public_reference, payment_reference=payment.public_reference,
            provider_payment_reference=payment.provider_reference or '', amount=refund.amount, currency=refund.currency,
            scenario_hint=payment.msisdn_last4,
        ))
    except ProviderRejected:
        with transaction.atomic():
            lock_row(Payment, payment.pk)
            _refund_move(refund, payment, states.R_FAILED, source='SYSTEM', reason='provider_rejected',
                         failure_reason='provider_rejected')
        return refund
    except ProviderError:
        return refund  # état inconnu : reste APPROVED, repris plus tard
    with transaction.atomic():
        lock_row(Payment, payment.pk)
        _refund_move(refund, payment, states.R_SUBMITTED, source='SYSTEM', reason='submitted',
                     provider_refund_reference=reference, submitted_at=timezone.now())
    refund.refresh_from_db()
    return refund


def reject_refund(refund_id, actor):
    ensure_finance_staff(actor)
    with transaction.atomic():
        payment_id = Refund.objects.values_list('payment_id', flat=True).get(pk=refund_id)
        lock_row(Payment, payment_id)
        refund = Refund.objects.select_related('payment').get(pk=refund_id)
        if not _refund_move(refund, refund.payment, states.R_REJECTED, source='STAFF', reason='rejected'):
            raise CodedAPIException("Ce remboursement ne peut plus être rejeté.", 'refund_not_rejectable', 409)
        record_audit(actor, 'REFUND_REJECTED', target=refund, details='')
    return refund


def _apply_refund_event(refund_id, event, stored):
    """Confirmation signée d'un remboursement (verrou du paiement déjà pris par l'appelant)."""
    refund = Refund.objects.select_related('payment').get(pk=refund_id)
    if refund.status in (states.R_REFUNDED, states.R_FAILED):
        return 'duplicate'
    if event.outcome == 'SUCCESS':
        if event.amount != refund.amount or event.currency != refund.currency:
            _open_case('AMOUNT_MISMATCH', payment=refund.payment, refund=refund, dedup_key=f'REFUND_MISMATCH:{refund.id}',
                       detail='refund_amount_mismatch')
            return 'flagged'
        # APPROVED -> REFUNDED est permis : la confirmation signée peut précéder l'enregistrement de la transmission.
        moved = _refund_move(refund, refund.payment, states.R_REFUNDED, source='WEBHOOK', provider_event=stored,
                             refunded_at=timezone.now())
        if not moved:
            # Succès signé sur un remboursement jamais approuvé (REQUESTED, rejeté, annulé) : argent sorti sans
            # décision du personnel, un cas de rapprochement est ouvert.
            _open_case('INCOHERENT_EVENT', payment=refund.payment, refund=refund,
                       dedup_key=f'REFUND_UNEXPECTED_SUCCESS:{refund.id}', detail='refund_success_unexpected')
    else:
        moved = _refund_move(refund, refund.payment, states.R_FAILED, source='WEBHOOK', provider_event=stored,
                             failure_reason='provider_failed')
    return 'applied' if moved else 'flagged'


def poll_refunds() -> dict:
    """Interroge les remboursements soumis (et retransmet les approuvés non transmis) ; la confirmation vient
    du fournisseur seulement."""
    provider = get_active_provider()
    counts = {'refunded': 0, 'failed': 0, 'pending': 0}
    if provider is None:
        return counts
    for refund in Refund.objects.filter(status__in=(states.R_APPROVED, states.R_SUBMITTED)):
        if refund.status == states.R_APPROVED:
            submit_refund(refund.pk)
            continue
        try:
            remote = provider.fetch_refund_status(refund.public_reference)
        except ProviderError:
            continue
        if remote.status not in ('SUCCESS', 'FAILED'):
            counts['pending'] += 1
            continue
        with transaction.atomic():
            lock_row(Payment, refund.payment_id)
            fresh = Refund.objects.select_related('payment').get(pk=refund.pk)
            if remote.status == 'SUCCESS' and remote.amount == fresh.amount and remote.currency == fresh.currency:
                counts['refunded'] += int(_refund_move(
                    fresh, fresh.payment, states.R_REFUNDED, source='RECONCILIATION', refunded_at=timezone.now()))
            elif remote.status == 'SUCCESS':
                _open_case('AMOUNT_MISMATCH', payment=fresh.payment, refund=fresh, dedup_key=f'REFUND_MISMATCH:{fresh.id}',
                           detail='refund_amount_mismatch')
            elif remote.status == 'FAILED':
                counts['failed'] += int(_refund_move(
                    fresh, fresh.payment, states.R_FAILED, source='RECONCILIATION', failure_reason='provider_failed'))
    return counts


# --- Rapprochement ----------------------------------------------------------------------------------------------------

def reconcile(run_date=None) -> ReconciliationRun:
    """Compare le relevé du fournisseur du jour au journal local ; ouvre un cas par écart (idempotent : un même
    écart ne rouvre pas de cas, rejouer le même jour reprend la même exécution). Un succès fournisseur dont le
    webhook est manquant est rattrapé par la voie authentifiée habituelle, et signalé."""
    provider = get_active_provider()
    if provider is None:
        raise PaymentsDisabled()
    run_date = run_date or timezone.localdate()
    run, _ = ReconciliationRun.objects.get_or_create(provider=provider.name, run_date=run_date)
    try:
        lines = provider.fetch_statement(run_date)
        for line in lines:
            if line.kind != 'PAYMENT':
                continue
            payment = Payment.objects.filter(public_reference=line.merchant_reference).first()
            if payment is None:
                _open_case('UNKNOWN_PROVIDER_PAYMENT', dedup_key=f'UNKNOWN:{line.provider_reference}',
                           detail='unknown_provider_payment', run=run)
                continue
            if line.status == 'SUCCESS':
                if payment.status == states.SUCCESSFUL:
                    if line.amount != payment.total_amount or line.currency != payment.currency:
                        _open_case('AMOUNT_MISMATCH', payment=payment, dedup_key=f'AMOUNT_MISMATCH:{payment.id}:{run_date}',
                                   detail='statement_amount', run=run)
                else:
                    apply_provider_outcome(payment.pk, 'SUCCESS', amount=line.amount, currency=line.currency,
                                           source='RECONCILIATION', provider_reference=line.provider_reference)
                    _open_case('MISSING_WEBHOOK', payment=payment, dedup_key=f'MISSING_WEBHOOK:{payment.id}',
                               detail='caught_up', run=run)
            elif line.status == 'FAILED' and payment.status == states.SUCCESSFUL:
                _open_case('LOCAL_SUCCESS_PROVIDER_FAILED', payment=payment,
                           dedup_key=f'LOCAL_SUCCESS_PROVIDER_FAILED:{payment.id}', run=run)
        run.local_count = Payment.objects.filter(provider=provider.name, created_at__date=run_date).count()
        run.provider_count = len(lines)
        run.status, run.error_code = 'COMPLETED', ''
    except ProviderError:
        run.status, run.error_code = 'FAILED', 'provider_unavailable'
    run.cases_opened = ReconciliationCase.objects.filter(run=run).count()
    run.finished_at = timezone.now()
    run.save()
    return run


def resolve_case(case_id, actor, resolution_code, notes=''):
    """Clôt un cas (le personnel a examiné l'écart). N'a aucun effet sur le statut du paiement : une correction
    est une nouvelle écriture, jamais une réécriture. Journalisé (règle 12)."""
    ensure_finance_staff(actor)
    with transaction.atomic():
        updated = ReconciliationCase.objects.filter(pk=case_id, status='OPEN').update(
            status='RESOLVED', resolved_by_id=actor.pk, resolved_at=timezone.now(),
            resolution_code=resolution_code[:30], notes=notes[:1000],
        )
        if not updated:
            raise CodedAPIException("Ce cas est déjà résolu ou introuvable.", 'case_not_open', 409)
        case = ReconciliationCase.objects.get(pk=case_id)
        record_audit(actor, 'RECONCILIATION_CASE_RESOLVED', target=case, details=f'resolution={resolution_code[:30]}')
    return case

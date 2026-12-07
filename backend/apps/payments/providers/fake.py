"""Faux fournisseur Mobile Money : déterministe, pour les tests et la démonstration. Jamais en production.

Même route et même vérification de signature que le réel : HMAC-SHA256 de « <t>.<corps> » avec
PAYMENTS_FAKE_WEBHOOK_SECRET, en-tête `X-Connecte-Signature: t=<epoch>,v1=<hex>`. Le scénario vient des 4 derniers
chiffres du numéro de test :

  0001 succès · 0002 échec · 0003 expiration (aucun webhook, relevé « échec ») · 0004 succès différé (envoyé par
  `fake_provider_deliver`) · 0005 succès envoyé DEUX fois · 0006 webhook jamais reçu (relevé « succès », rattrapé par
  le rapprochement) · 0007 montant différent · 0008 délai dépassé à la création · 0009 webhook AVANT la réponse
  de création · 0010 remboursement réussi · 0011 remboursement en échec. Autre fin : succès.
"""
import hashlib
import hmac
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

from django.db import transaction
from django.utils import timezone

from .. import conf
from ..models import FakeProviderEntry
from .base import (
    ChargeRequest, ChargeResult, InvalidPayload, InvalidSignature, ParsedEvent, PaymentProvider, ProviderRejected,
    ProviderTimeout, RefundRequest, RemoteStatus, StatementLine,
)

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = 'X-Connecte-Signature'
SIGNATURE_META = 'HTTP_X_CONNECTE_SIGNATURE'
EVENT_STATUS = {
    'payment.succeeded': ('PAYMENT', 'SUCCESS'), 'payment.failed': ('PAYMENT', 'FAILED'),
    'refund.succeeded': ('REFUND', 'SUCCESS'), 'refund.failed': ('REFUND', 'FAILED'),
}


def sign(secret: str, raw_body: bytes, timestamp: Optional[int] = None) -> str:
    """En-tête de signature pour `raw_body` (utilisé par le faux fournisseur et par les tests)."""
    timestamp = int(time.time()) if timestamp is None else int(timestamp)
    digest = hmac.new(secret.encode(), f'{timestamp}.'.encode() + raw_body, hashlib.sha256).hexdigest()
    return f't={timestamp},v1={digest}'


def scenario_for(msisdn: str) -> str:
    return {
        '0001': 'success', '0002': 'failure', '0003': 'expiry', '0004': 'deferred', '0005': 'double',
        '0006': 'no_webhook', '0007': 'amount_mismatch', '0008': 'timeout', '0009': 'early_webhook',
    }.get((msisdn or '')[-4:], 'success')


class FakeProvider(PaymentProvider):
    name = 'fake'
    # Démonstration (DEMO-D) : reversement DIRECT au bénéficiaire SIMULÉ (la plateforme ne détient jamais les fonds,
    # règle 9). Tout autre fournisseur doit le déclarer lui-même, sinon billets, abonnements et dons restent refusés.
    supports_merchant_payout = True
    accepted_methods = ('MPESA', 'ORANGE_MONEY', 'AIRTEL_MONEY')

    # --- Création -------------------------------------------------------------------------------------
    def create_payment(self, request: ChargeRequest) -> ChargeResult:
        digits = ''.join(ch for ch in (request.msisdn or '') if ch.isdigit())
        if request.method in ('MPESA', 'ORANGE_MONEY', 'AIRTEL_MONEY') and len(digits) < 9:
            raise ProviderRejected('invalid_msisdn')
        scenario = scenario_for(digits)
        if scenario == 'timeout':
            raise ProviderTimeout('simulated_timeout')
        # Idempotent côté « fournisseur » : même référence marchande = même transaction (nouvelle tentative).
        entry = FakeProviderEntry.objects.filter(merchant_reference=request.merchant_reference, kind='PAYMENT').first()
        if entry is None:
            status = {'failure': 'FAILED', 'expiry': 'FAILED', 'no_webhook': 'SUCCESS'}.get(scenario, 'SUCCESS')
            planned = {'success': 1, 'failure': 1, 'early_webhook': 1, 'amount_mismatch': 1, 'deferred': 1,
                       'double': 2}.get(scenario, 0)
            entry = FakeProviderEntry.objects.create(
                merchant_reference=request.merchant_reference, provider_reference='FP-' + uuid.uuid4().hex[:12].upper(),
                kind='PAYMENT', amount=request.amount, currency=request.currency, status=status, scenario=scenario,
                deliveries_planned=planned, statement_date=timezone.localdate(),
                webhook_amount=(request.amount + Decimal('1.00')) if scenario == 'amount_mismatch' else None,
            )
        if scenario == 'early_webhook':
            # Le webhook arrive AVANT la fin de la création : même vue, même signature.
            deliver_entry(entry)
        elif conf.fake_auto_deliver() and scenario in ('success', 'failure', 'double', 'amount_mismatch'):
            # Démonstration : le webhook part quelques secondes APRÈS la réponse, comme chez un vrai opérateur.
            transaction.on_commit(lambda pk=entry.pk: _schedule_delivery(pk))
        return ChargeResult(provider_reference=entry.provider_reference)

    def fetch_status(self, merchant_reference: str) -> RemoteStatus:
        entry = FakeProviderEntry.objects.filter(merchant_reference=merchant_reference, kind='PAYMENT').first()
        if entry is None:
            return RemoteStatus(status='UNKNOWN')
        if entry.scenario == 'expiry':
            return RemoteStatus(status='FAILED', provider_reference=entry.provider_reference)
        return RemoteStatus(
            status=entry.status, amount=entry.amount, currency=entry.currency, provider_reference=entry.provider_reference,
        )

    # --- Webhook --------------------------------------------------------------------------------------
    def verify_signature(self, raw_body: bytes, headers, tolerance_seconds: int, now: Optional[datetime] = None) -> None:
        secret = conf.fake_webhook_secret()
        if not secret:
            raise InvalidSignature('secret_not_configured')
        header = headers.get(SIGNATURE_META) or headers.get(SIGNATURE_HEADER) or ''
        parts = dict(item.split('=', 1) for item in header.split(',') if '=' in item)
        try:
            timestamp = int(parts.get('t', ''))
        except ValueError:
            raise InvalidSignature('missing_or_malformed') from None
        received = parts.get('v1', '')
        if not received:
            raise InvalidSignature('missing_or_malformed')
        expected = hmac.new(secret.encode(), f'{timestamp}.'.encode() + raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), received.encode()):  # temps constant
            raise InvalidSignature('bad_signature')
        current = (now or datetime.now(dt_timezone.utc)).timestamp()
        if abs(current - timestamp) > tolerance_seconds:
            raise InvalidSignature('outside_tolerance')

    def parse_event(self, raw_body: bytes) -> ParsedEvent:
        try:
            data = json.loads(raw_body.decode('utf-8'))
            event_id = str(data['event_id'])[:100]
            kind, outcome = EVENT_STATUS[data['type']]
            amount = Decimal(str(data['amount'])) if data.get('amount') not in (None, '') else None
            merchant = str(data.get('merchant_reference', ''))[:20]
            provider_ref = str(data.get('provider_reference', ''))[:100]
            currency = str(data.get('currency', ''))[:3]
        except (ValueError, KeyError, TypeError, InvalidOperation, AttributeError):
            raise InvalidPayload('unreadable') from None
        if not event_id:
            raise InvalidPayload('no_event_id')
        payload = {  # liste blanche
            'event_id': event_id, 'type': data['type'], 'merchant_reference': merchant,
            'provider_reference': provider_ref, 'amount': str(amount) if amount is not None else None,
            'currency': currency, 'occurred_at': str(data.get('occurred_at', ''))[:40],
        }
        return ParsedEvent(event_id, kind, outcome, merchant, provider_ref, amount, currency, payload)

    # --- Remboursement ----------------------------------------------------------------------------------
    def create_refund(self, request: RefundRequest) -> str:
        entry = FakeProviderEntry.objects.filter(merchant_reference=request.merchant_reference, kind='REFUND').first()
        if entry is None:
            failing = request.scenario_hint == '0011'
            entry = FakeProviderEntry.objects.create(
                merchant_reference=request.merchant_reference, provider_reference='FR-' + uuid.uuid4().hex[:12].upper(),
                kind='REFUND', amount=request.amount, currency=request.currency,
                status='FAILED' if failing else 'SUCCESS', scenario='refund_failure' if failing else 'refund_success',
                deliveries_planned=1, statement_date=timezone.localdate(),
            )
        return entry.provider_reference

    def fetch_refund_status(self, merchant_reference: str) -> RemoteStatus:
        entry = FakeProviderEntry.objects.filter(merchant_reference=merchant_reference, kind='REFUND').first()
        if entry is None:
            return RemoteStatus(status='UNKNOWN')
        return RemoteStatus(status=entry.status, amount=entry.amount, currency=entry.currency,
                            provider_reference=entry.provider_reference)

    def fetch_statement(self, day) -> list:
        return [
            StatementLine(e.merchant_reference, e.provider_reference, e.kind, e.amount, e.currency, e.status)
            for e in FakeProviderEntry.objects.filter(statement_date=day).order_by('created_at')
        ]


def _schedule_delivery(entry_pk):
    def run():
        from django.db import connections
        try:
            deliver_entry(FakeProviderEntry.objects.get(pk=entry_pk))
        except Exception:  # démonstration : `fake_provider_deliver --all` permet de relancer
            logger.exception("Faux fournisseur : envoi différé impossible.")
        finally:
            connections.close_all()

    timer = threading.Timer(conf.fake_deliver_delay_seconds(), run)
    timer.daemon = True
    timer.start()


def build_event_body(entry: FakeProviderEntry, *, event_id: Optional[str] = None) -> bytes:
    prefix = 'payment' if entry.kind == 'PAYMENT' else 'refund'
    suffix = 'succeeded' if entry.status == 'SUCCESS' else 'failed'
    amount = entry.webhook_amount if entry.webhook_amount is not None else entry.amount
    body = {
        'event_id': event_id or f'evt_{entry.provider_reference}',
        'type': f'{prefix}.{suffix}', 'merchant_reference': entry.merchant_reference,
        'provider_reference': entry.provider_reference, 'amount': str(amount), 'currency': entry.currency,
        'occurred_at': timezone.now().isoformat(),
    }
    return json.dumps(body, sort_keys=True).encode()


def deliver_entry(entry: FakeProviderEntry, *, client=None):
    """Envoie les webhooks planifiés de `entry` par la VUE du webhook (aucun raccourci de service, aucune route
    « marquer payé »). Un événement « double » est envoyé deux fois avec le même identifiant. Renvoie les réponses."""
    from django.conf import settings as dj_settings
    from django.test import Client

    if not conf.fake_provider_allowed():
        raise RuntimeError("Faux fournisseur non autorisé dans cet environnement.")
    secret = conf.fake_webhook_secret()
    host = next((h for h in dj_settings.ALLOWED_HOSTS if h and not h.startswith('.') and h != '*'), 'localhost')
    client = client or Client(SERVER_NAME=host)
    responses = []
    remaining = max(entry.deliveries_planned - entry.deliveries_done, 0)
    for _ in range(remaining):
        body = build_event_body(entry)  # même event_id à chaque envoi
        # `occurred_at` change entre deux envois : le corps diffère, l'identifiant d'événement reste le même.
        response = client.post(
            f'/api/v1/payments/webhooks/{FakeProvider.name}/', data=body, content_type='application/json',
            **{SIGNATURE_META: sign(secret, body)},
        )
        responses.append(response)
        if response.status_code == 200:  # un envoi refusé reste à refaire
            FakeProviderEntry.objects.filter(pk=entry.pk).update(deliveries_done=entry.deliveries_done + 1)
            entry.deliveries_done += 1
    return responses

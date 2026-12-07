"""Aides de test communes (fausse configuration du fournisseur, webhooks signés, achats)."""
import json

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient

from apps.identity.models import Membership, Organization, User
from apps.marketplace.tests import MarketplaceTestBase
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import FakeProviderEntry, Payment
from .providers.fake import SIGNATURE_META, deliver_entry, sign

SECRET = 'test-secret-not-a-real-one'
FAKE = dict(
    PAYMENTS_PROVIDER='fake', PAYMENTS_ALLOW_FAKE_PROVIDER=True, PAYMENTS_FAKE_WEBHOOK_SECRET=SECRET,
    DJANGO_ENV='test', PAYMENTS_FAKE_AUTO_DELIVER=False, PAYMENTS_DEMO_STAFF_BYPASS=False,
)
WEBHOOK_URL = '/api/v1/payments/webhooks/fake/'


def fake_provider(cls):
    """Décorateur de classe : faux fournisseur autorisé, hors production."""
    return override_settings(**FAKE)(cls)


def msisdn(last4):
    return f'+24381000{last4}'


def ctx_header(context_type, context_id):
    return {'HTTP_X_CONTEXT': f'{context_type}:{context_id}'}


class PaymentsBase(MarketplaceTestBase):
    """Utilisateurs, organisation et clients API ; sert aux trois suites (paiements, plans, promotions)."""

    def setUp(self):
        super().setUp()
        cache.clear()  # les limitations de débit ne doivent pas déborder d'un test à l'autre
        self.owner = User.objects.create_user(email='owner@example.com', password='x', full_name='Propriétaire')
        self.org = Organization.objects.create(name='Atelier Démo', org_type='ENTREPRISE')
        Membership.objects.create(organization=self.org, user=self.owner, role='OWNER')
        self.keys = 0

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(User.objects.get(pk=user.pk))
        return client

    def member(self, role, email=None):
        user = User.objects.create_user(email=email or f'{role.lower()}@example.com', password='x', full_name=role)
        Membership.objects.create(organization=self.org, user=user, role=role)
        return user

    def key(self):
        self.keys += 1
        return f'test-key-{self.keys:08d}'

    # --- webhooks ---------------------------------------------------------------------------------------------
    def webhook(self, body, *, secret=SECRET, timestamp=None, signed=True):
        raw = body if isinstance(body, bytes) else json.dumps(body, sort_keys=True).encode()
        extra = {SIGNATURE_META: sign(secret, raw, timestamp)} if signed else {}
        return APIClient().post(WEBHOOK_URL, data=raw, content_type='application/json', **extra)

    def deliver_all(self):
        """Le faux fournisseur envoie ses webhooks planifiés (par la VUE du webhook), puis l'outbox est diffusée."""
        for entry in FakeProviderEntry.objects.all():
            deliver_entry(entry)
        dispatch_outbox_now()

    def event_body(self, payment, kind='payment.succeeded', event_id=None, amount=None):
        return {
            'event_id': event_id or f'evt_{payment.public_reference}_{kind}', 'type': kind,
            'merchant_reference': payment.public_reference, 'provider_reference': payment.provider_reference or '',
            'amount': str(amount if amount is not None else payment.total_amount), 'currency': payment.currency,
            'occurred_at': '2026-12-07T10:00:00Z',
        }

    def make_payment(self, last4='0001', amount='10.00', currency='USD', purpose_type='plan', key=None, user=None,
                     purpose_id=None):
        import uuid
        user = user or self.owner
        result = services.create_payment(
            idempotency_key=key or self.key(), payer_user_id=user.pk, payer_context_type='USER', payer_context_id=user.pk,
            purpose_type=purpose_type, purpose_id=purpose_id or uuid.uuid4(), item_amount=amount, currency=currency, method='MPESA',
            msisdn=msisdn(last4),
        )
        return Payment.objects.get(pk=result.payment_id)

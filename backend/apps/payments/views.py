"""Vues du moteur de paiement : lecture, webhook signé, actions du personnel.

Aucune route authentifiée ne marque un paiement réussi, échoué ou remboursé (règle 7) : le seul chemin vers
`SUCCESSFUL` est le webhook dont la signature est vérifiée (ou l'interrogation authentifiée du fournisseur).
"""
from rest_framework import permissions
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.common.exception_handler import CodedAPIException
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services

from . import plans_services, services, states
from .api_helpers import WebhookThrottle, idempotency_key, no_store, ok, paginated
from .models import Payment, ReconciliationCase, Refund
from .serializers import case_dict, payment_dict, refund_dict

MAX_WEBHOOK_BYTES = 64 * 1024


class WebhookView(APIView):
    """`POST /payments/webhooks/<provider>/` : public, sans JWT (CSRF sans objet : aucune session). Le corps brut est
    lu tel quel pour la signature ; la réponse ne contient jamais de donnée d'un paiement."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = []  # pas de limite avant la signature : voir `services.handle_webhook` (échecs seulement)
    acting_context_exempt = "webhook du fournisseur : appel serveur à serveur, authentifié par signature"

    def post(self, request, provider):
        raw = request.body
        if len(raw) > MAX_WEBHOOK_BYTES:
            return Response({'detail': "Corps trop volumineux.", 'code': 'invalid_payload'}, status=400)
        result = services.handle_webhook(provider, raw, request.META, client_ident=WebhookThrottle().get_ident(request))
        return no_store(Response(result.body, status=result.http_status))


class PaymentListView(identity_services.ActingContextMixin, APIView):
    """`GET /payments/payments/` : paiements du contexte actif (personnel : les siens)."""

    def get(self, request):
        ctx = self.acting_context
        plans_services.ensure_billing(ctx, 'view')
        qs = Payment.objects.filter(payer_context_type=ctx.type, payer_context_id=ctx.id)
        if ctx.type != CONTEXT_ORGANIZATION:
            qs = qs.filter(payer_id=request.user.pk)
        for param in ('status', 'purpose_type'):
            if request.query_params.get(param):
                qs = qs.filter(**{param: request.query_params[param]})
        return paginated(self, qs.order_by('-created_at', 'id'), payment_dict)


class PaymentDetailView(identity_services.ActingContextMixin, APIView):
    """`GET /payments/payments/<uuid>/` : le payeur, ou un membre du contexte payeur avec droit de facturation.
    Tout autre appelant reçoit 404."""

    def get(self, request, pk):
        payment = Payment.objects.filter(pk=pk).first()
        if payment is None:
            raise NotFound("Introuvable.")
        if payment.payer_id != request.user.pk:
            plans_services.ensure_billing_on(request.user, payment.payer_context_type, payment.payer_context_id, 'view')
        return ok(payment_dict(payment))


# --- Personnel (finance) : droit Django + seconde authentification (crochet) -------------------------------------------

class _StaffView(APIView):
    acting_context_exempt = "personnel : action de back-office hors contexte, droit Django et seconde authentification"


class StaffRefundCreateView(_StaffView):
    """`POST /payments/staff/refunds/` : `payment_id`, `amount`, `reason_code`, `notes` ; `Idempotency-Key`."""

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        payment_id = parse_uuid(data.get('payment_id'))
        if payment_id is None or not data.get('amount') or not data.get('reason_code'):
            raise CodedAPIException("payment_id, amount et reason_code sont obligatoires.", 'invalid', 400)
        if str(data['reason_code']) not in states.STAFF_REFUND_REASONS:
            raise CodedAPIException(
                {'reason_code': ["Motif inconnu."]}, 'invalid', 400)
        try:
            refund = services.request_refund(
                payment_id, data['amount'], str(data['reason_code']), str(data.get('notes', '')),
                source=Refund.SOURCE_STAFF, requested_by_id=request.user.pk, idempotency_key=idempotency_key(request),
                actor=request.user,
            )
        except (ArithmeticError, ValueError):
            raise CodedAPIException({'amount': ["Montant invalide."]}, 'invalid', 400) from None
        return ok(refund_dict(refund), status=201)


class StaffRefundDecisionView(_StaffView):
    """`POST /payments/staff/refunds/<uuid>/approve|reject/`."""

    decision = 'approve'

    def post(self, request, pk):
        services.ensure_finance_staff(request.user)  # avant toute lecture : aucun oracle d'existence
        if not Refund.objects.filter(pk=pk).exists():
            raise NotFound("Introuvable.")
        if self.decision == 'approve':
            refund = services.approve_refund(pk, request.user)
        else:
            refund = services.reject_refund(pk, request.user)
        return ok(refund_dict(refund))


class StaffCaseListView(_StaffView):
    """`GET /payments/staff/cases/` : écarts de rapprochement ouverts (filtre `status`)."""

    def get(self, request):
        services.ensure_finance_staff(request.user)
        qs = ReconciliationCase.objects.all()
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return paginated(self, qs.order_by('-created_at', 'id'), case_dict)


class StaffCaseResolveView(_StaffView):
    """`POST /payments/staff/cases/<uuid>/resolve/` : `resolution_code`, `notes`."""

    def post(self, request, pk):
        data = request.data if isinstance(request.data, dict) else {}
        code = str(data.get('resolution_code', '')).strip()
        if not code:
            raise CodedAPIException({'resolution_code': ["Ce champ est obligatoire."]}, 'invalid', 400)
        case = services.resolve_case(pk, request.user, code, str(data.get('notes', '')))
        return ok(case_dict(case))

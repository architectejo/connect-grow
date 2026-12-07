"""Vues des plans et droits commerciaux (`/api/v1/entitlements/`). Un plan n'ouvre aucune permission (règle 2)."""
from rest_framework import permissions
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView

from apps.common.contexts import ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination
from apps.identity import services as identity_services

from . import plans_services, services as payment_services
from .api_helpers import (
    PurchaseThrottle, idempotency_key, no_store, ok, paginated, payment_input, replayed,
)
from .models import Entitlement, Purchase
from .serializers import payment_dict

HOLDER_TYPES = ('USER', 'PROVIDER', 'ORGANIZATION')


def purchase_dict(purchase):
    payment = payment_services.get_payment(purchase.payment_id) if purchase.payment_id else None
    entitlement = purchase.entitlements.order_by('created_at').first()
    version = purchase.product_version
    return {
        'id': str(purchase.id), 'status': purchase.status, 'close_reason': purchase.close_reason,
        'product': {'code': purchase.product_code, 'name': version.name, 'version': version.version,
                    'period_days': version.period_days},
        'holder': {'type': purchase.holder_type, 'id': str(purchase.holder_id)},
        'currency': purchase.currency, 'price_paid': str(purchase.price_paid), 'created_at': purchase.created_at,
        'paid_at': purchase.paid_at,
        'entitlement': {'id': str(entitlement.id), 'status': entitlement.status, 'starts_at': entitlement.starts_at,
                        'expires_at': entitlement.expires_at} if entitlement else None,
        'payment': payment_dict(payment) if payment else None,
    }


def _entitlement_dict(ent):
    return {
        'id': str(ent.id), 'status': ent.status, 'status_reason': ent.status_reason, 'source': ent.source,
        'product': {'code': ent.product_version.product.code, 'name': ent.product_version.name,
                    'version': ent.product_version.version},
        'starts_at': ent.starts_at, 'expires_at': ent.expires_at,
        'purchase_id': str(ent.purchase_id) if ent.purchase_id else None,
        'history': [{'from_status': h.from_status, 'to_status': h.to_status, 'reason': h.reason, 'at': h.created_at}
                    for h in ent.history.order_by('created_at')],
    }


class PlanListView(APIView):
    """`GET /entitlements/plans/` : public, mis en cache 60 s. Aucune donnée personnelle."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        holder_type = request.query_params.get('holder_type')
        currency = request.query_params.get('currency')
        if holder_type and holder_type not in HOLDER_TYPES:
            holder_type = None
        plans = plans_services.list_plans(holder_type, currency if currency in ('USD', 'CDF') else None)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(plans, request, view=self)
        response = paginator.get_paginated_response(page)
        response['Cache-Control'] = 'public, max-age=60'
        return response


class SummaryView(identity_services.ActingContextMixin, APIView):
    """`GET /entitlements/summary/` : limites effectives et usage du contexte actif. Sans droit de facturation, la
    réponse est « limitée » : jamais de prix, de produit, d'échéance ni de paiement."""

    def get(self, request):
        ctx = self.acting_context
        try:
            plans_services.ensure_billing(ctx, 'view')
            full = True
        except ContextDenied:
            full = False
        return ok(plans_services.summary(ctx, full=full))


class RightsView(identity_services.ActingContextMixin, APIView):
    """`GET /entitlements/rights/` : droits du contexte (droit de facturation requis)."""

    def get(self, request):
        ctx = self.acting_context
        plans_services.ensure_billing(ctx, 'view')
        qs = Entitlement.objects.filter(holder_type=ctx.type, holder_id=ctx.id).select_related('product_version__product')
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return paginated(self, qs.order_by('-created_at', 'id'), _entitlement_dict)


class PurchaseListCreateView(identity_services.ActingContextMixin, APIView):
    """`GET|POST /entitlements/purchases/`. Le POST exige `Idempotency-Key` ; il ne renvoie jamais un paiement réussi
    à la création : seul le webhook signé active le droit."""

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.request.method == 'POST':
            throttles.append(PurchaseThrottle())
        return throttles

    def get(self, request):
        ctx = self.acting_context
        plans_services.ensure_billing(ctx, 'view')
        qs = Purchase.objects.filter(holder_type=ctx.type, holder_id=ctx.id).select_related('product_version')
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return paginated(self, qs.order_by('-created_at', 'id'), purchase_dict)

    def post(self, request):
        ctx = self.acting_context
        key = idempotency_key(request)
        data = request.data if isinstance(request.data, dict) else {}
        method, msisdn = payment_input(data)
        code, currency = data.get('product_code'), data.get('currency')
        if not isinstance(code, str) or not code or currency not in ('USD', 'CDF'):
            errors = {}
            if not isinstance(code, str) or not code:
                errors['product_code'] = ["Ce champ est obligatoire."]
            if currency not in ('USD', 'CDF'):
                errors['currency'] = ["Devise non acceptée."]
            raise CodedAPIException(errors, 'invalid', 400)
        purchase, created = plans_services.create_purchase(
            user=request.user, ctx=ctx, product_code=code, currency=currency, method=method, msisdn=msisdn,
            idempotency_key=key,
        )
        return replayed(ok(purchase_dict(purchase), status=201 if created else 200), created)


class PurchaseDetailView(identity_services.ActingContextMixin, APIView):
    """`GET /entitlements/purchases/<uuid>/` : lecture de l'état (le front l'interroge tant que le paiement n'est
    pas final). 404 pour un tiers."""

    def get(self, request, pk):
        purchase = Purchase.objects.filter(pk=pk).select_related('product_version').first()
        if purchase is None:
            raise NotFound("Introuvable.")
        plans_services.ensure_billing_on(request.user, purchase.holder_type, purchase.holder_id, 'view')
        return ok(purchase_dict(purchase))


class PurchaseCancelView(identity_services.ActingContextMixin, APIView):
    """`POST /entitlements/purchases/<uuid>/cancel/` : annule un achat dont le paiement n'a jamais été transmis."""

    def post(self, request, pk):
        purchase = Purchase.objects.filter(pk=pk).first()
        if purchase is None:
            raise NotFound("Introuvable.")
        ctx = plans_services.ensure_billing_on(request.user, purchase.holder_type, purchase.holder_id, 'view')
        plans_services.ensure_billing(ctx, 'purchase')  # un administrateur voit (404 sinon) mais n'annule pas (403)
        purchase = plans_services.cancel_purchase(purchase.pk, request.user)
        return ok(purchase_dict(purchase))

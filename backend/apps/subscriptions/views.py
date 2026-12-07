"""Vues des abonnements : fines, tout le métier est dans `services.py`. Aucune route ne marque une période « payée »."""
from rest_framework import permissions
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination
from apps.identity import services as identity_services
from apps.payments.api_helpers import PurchaseThrottle, idempotency_key, no_store, ok, payment_input, replayed

from . import services
from .models import Subscription, SubscriptionPlan
from .serializers import PlanInput, PlanPresenter, SubscriptionPresenter, managed_subscribers


def _validated(serializer_class, data, partial=False):
    serializer = serializer_class(data=data, partial=partial)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def _page(view, queryset, render):
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, view.request, view=view)
    return paginator.get_paginated_response(render(page))


def _status_filter(request):
    value = request.query_params.get('status')
    allowed = [status for status, _ in Subscription.STATUS_CHOICES]
    if value and value not in allowed:
        raise CodedAPIException({'status': [f"Valeurs admises : {', '.join(allowed)}."]}, 'invalid', 400)
    return value


def _plans(request, managed=False):
    def render(plans):
        presenter = PlanPresenter(request, plans, managed=managed)
        return [presenter.plan(p, managed=managed) for p in plans]
    return render


def _subscription_body(request, subscription):
    subscription = services.subscriptions_of(subscription.subscriber_id).get(pk=subscription.pk)
    return SubscriptionPresenter(request, [subscription]).subscription(subscription)


# --- Public -----------------------------------------------------------------------------------------------------

class _PublicView(APIView):
    acting_context_exempt = "lecture publique, indépendante du demandeur"
    authentication_classes = []  # un jeton périmé ne casse pas la page publique
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']


class PlanListView(_PublicView):
    def get(self, request):
        params = request.query_params
        queryset = services.public_plans(params.get('owner_type'), params.get('owner_id'))
        return _page(self, queryset.order_by('price', 'created_at', 'id'), _plans(request))


class PlanDetailView(_PublicView):
    def get(self, request, pk):
        plan = services.get_public_plan(pk)
        return Response(PlanPresenter(request, [plan]).plan(plan))


# --- Abonné ---------------------------------------------------------------------------------------------------------

class _PersonalView(APIView):
    acting_context_exempt = "abonnements toujours personnels : le compte connecté, jamais un contexte d'organisation"
    permission_classes = [permissions.IsAuthenticated]


def _payment_only(data):
    """Le prix vient de la base : un montant envoyé est refusé ; seul le bloc `payment` est lu."""
    return payment_input(data)


class SubscribeView(_PersonalView):
    parser_classes = [JSONParser]
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return [*super().get_throttles(), PurchaseThrottle()]

    def post(self, request, pk):
        key = idempotency_key(request)
        method, msisdn = _payment_only(request.data if isinstance(request.data, dict) else {})
        result = services.subscribe(user=request.user, plan_id=pk, idempotency_key=key, method=method, msisdn=msisdn)
        return replayed(ok(_subscription_body(request, result.subscription), status=201 if result.created else 200),
                        result.created)


class RenewView(_PersonalView):
    parser_classes = [JSONParser]
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return [*super().get_throttles(), PurchaseThrottle()]

    def post(self, request, pk):
        key = idempotency_key(request)
        method, msisdn = _payment_only(request.data if isinstance(request.data, dict) else {})
        result = services.renew(user=request.user, subscription_id=pk, idempotency_key=key, method=method, msisdn=msisdn)
        return replayed(ok(_subscription_body(request, result.subscription), status=201 if result.created else 200),
                        result.created)


class CancelView(_PersonalView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        subscription = services.cancel(request.user, pk)
        return ok(_subscription_body(request, subscription))


class MineListView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        queryset = services.subscriptions_of(request.user.pk, _status_filter(request))

        def render(subscriptions):
            presenter = SubscriptionPresenter(request, subscriptions)
            return [presenter.subscription(s) for s in subscriptions]
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return no_store(paginator.get_paginated_response(render(page)))


class MineDetailView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        subscription = services.subscriptions_of(request.user.pk).filter(pk=pk).first()
        if subscription is None:
            raise NotFound("Abonnement introuvable.")
        return ok(SubscriptionPresenter(request, [subscription]).subscription(subscription))


# --- Propriétaire ---------------------------------------------------------------------------------------------------

def _managed_plan_body(request, plan):
    plan = SubscriptionPlan.objects.get(pk=plan.pk)
    return PlanPresenter(request, [plan], managed=True).plan(plan, managed=True)


class ManagePlanListCreateView(identity_services.ActingContextMixin, APIView):
    """`X-Context` : organisation ou prestataire pour le compte duquel on liste et on crée."""

    def get(self, request):
        ctx = services.ensure_owner_context(self.acting_context)
        identity_services.authorize(ctx, services.CAP_VIEW)
        queryset = services.managed_plans(ctx.type, ctx.id).order_by('price', 'created_at', 'id')
        return no_store(_page(self, queryset, _plans(request, managed=True)))

    def post(self, request):
        ctx = services.ensure_owner_context(self.acting_context)
        plan = services.create_plan(request.user, ctx, _validated(PlanInput, request.data))
        return ok(_managed_plan_body(request, plan), status=201)


class _ObjectView(APIView):
    acting_context_exempt = "autorisé d'après le contexte détenteur de la formule, jamais d'après l'en-tête"
    permission_classes = [permissions.IsAuthenticated]


class ManagePlanDetailView(_ObjectView):
    http_method_names = ['get', 'patch', 'head', 'options']

    def get(self, request, pk):
        plan, _ = services.get_managed_plan(request.user, pk, services.CAP_VIEW)
        return ok(_managed_plan_body(request, plan))

    def patch(self, request, pk):
        services.get_managed_plan(request.user, pk, services.CAP_EDIT)
        plan = services.update_plan(request.user, pk, _validated(PlanInput, request.data, partial=True))
        return ok(_managed_plan_body(request, plan))


class ManageSubscribersView(_ObjectView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        plan, _ = services.get_managed_plan(request.user, pk, services.CAP_VIEW)
        queryset = services.plan_subscribers(plan.pk, _status_filter(request))
        return no_store(_page(self, queryset, managed_subscribers))

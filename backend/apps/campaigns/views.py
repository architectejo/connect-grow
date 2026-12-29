"""Vues des campagnes : fines, tout le métier est dans `services.py`. Aucune route ne marque un don « payé »."""
from rest_framework import permissions
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.payments.api_helpers import PurchaseThrottle, idempotency_key, no_store, ok, payment_input, replayed

from . import services
from .models import Campaign, Donation
from .serializers import (
    CampaignInput, CampaignPresenter, DonationInput, DonationPresenter, SuspendInput, managed_donations,
)


def _validated(serializer_class, data, partial=False):
    serializer = serializer_class(data=data, partial=partial)
    serializer.is_valid(raise_exception=True)
    values = dict(serializer.validated_data)
    if hasattr(data, 'getlist') and 'donations_enabled' not in data:
        values.pop('donations_enabled', None)  # multipart : un booléen absent ne vaut pas « faux »
    return values


def _page(view, queryset, render):
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, view.request, view=view)
    return paginator.get_paginated_response(render(page))


def _cards(request):
    def render(campaigns):
        presenter = CampaignPresenter(request, campaigns)
        return [presenter.card(c) for c in campaigns]
    return render


def _managed_page(request):
    def render(campaigns):
        presenter = CampaignPresenter(request, campaigns)
        return [presenter.detail(c, managed=True) for c in campaigns]
    return render


def _managed(request, campaign, status=200):
    campaign = Campaign.objects.get(pk=campaign.pk)
    return ok(CampaignPresenter(request, [campaign]).detail(campaign, managed=True), status=status)


def _status_filter(request, allowed):
    value = request.query_params.get('status')
    if value and value not in allowed:
        raise CodedAPIException({'status': [f"Valeurs admises : {', '.join(allowed)}."]}, 'invalid', 400)
    return value


# --- Public -----------------------------------------------------------------------------------------------------

class _PublicView(APIView):
    acting_context_exempt = "lecture publique, indépendante du demandeur"
    authentication_classes = []  # un jeton périmé ne casse pas la page publique
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']


class CampaignListView(_PublicView):
    def get(self, request):
        params = request.query_params
        which = params.get('status', 'active')
        if which not in ('active', 'closed'):
            raise CodedAPIException({'status': ["Valeurs admises : active, closed."]}, 'invalid', 400)
        queryset = services.public_queryset()
        if which == 'active':
            queryset = queryset.filter(status=Campaign.ACTIVE).order_by('ends_at', 'id')
        else:
            queryset = queryset.filter(status=Campaign.CLOSED).order_by('-closed_at', 'id')
        if params.get('organization'):
            organization = parse_uuid(params['organization'])
            if organization is None:
                raise CodedAPIException({'organization': ["Identifiant invalide."]}, 'invalid', 400)
            queryset = queryset.filter(organization_id=organization)
        return _page(self, queryset, _cards(request))


class CampaignDetailView(_PublicView):
    def get(self, request, pk):
        campaign = services.get_public_campaign(pk)
        return Response(CampaignPresenter(request, [campaign]).detail(campaign))


# --- Dons du compte --------------------------------------------------------------------------------------------

class _PersonalView(APIView):
    acting_context_exempt = "dons toujours personnels : le compte connecté, jamais un contexte d'organisation"
    permission_classes = [permissions.IsAuthenticated]


class DonationCreateView(_PersonalView):
    parser_classes = [JSONParser]
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return [*super().get_throttles(), PurchaseThrottle()]

    def post(self, request, pk):
        key = idempotency_key(request)
        data = request.data if isinstance(request.data, dict) else {}
        values = _validated(DonationInput, data)
        # Le montant libre est le choix du donateur (validé plus haut) : seul le bloc `payment` passe par le contrôle commun.
        method, msisdn = payment_input({'payment': data.get('payment')})
        result = services.create_donation(
            user=request.user, campaign_id=pk, amount=values['amount'], currency=values.get('currency'),
            anonymous=values['anonymous'], message=values['message'], idempotency_key=key, method=method, msisdn=msisdn,
        )
        donation = services.donations_of(request.user.pk).get(pk=result.donation.pk)
        body = DonationPresenter(request, [donation]).donation(donation)
        return replayed(ok(body, status=201 if result.created else 200), result.created)


class DonationListView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        queryset = services.donations_of(request.user.pk)
        status = _status_filter(request, [value for value, _ in Donation.STATUS_CHOICES])
        if status:
            queryset = queryset.filter(status=status)

        def render(donations):
            presenter = DonationPresenter(request, donations)
            return [presenter.donation(d) for d in donations]
        return no_store(_page(self, queryset, render))


class DonationDetailView(_PersonalView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        donation = services.donations_of(request.user.pk).filter(pk=pk).first()
        if donation is None:
            raise NotFound("Don introuvable.")
        return ok(DonationPresenter(request, [donation]).donation(donation))


# --- ONG ---------------------------------------------------------------------------------------------------------

class ManageListCreateView(identity_services.ActingContextMixin, APIView):
    """`X-Context` : l'organisation (ONG) pour le compte de laquelle on liste et on crée."""

    def get(self, request):
        ctx = services.ensure_organization_context(self.acting_context)
        identity_services.authorize(ctx, services.CAP_VIEW)
        status = _status_filter(request, [value for value, _ in Campaign.STATUS_CHOICES])
        queryset = services.managed_queryset(ctx.id, status).order_by('-created_at', 'id')
        return no_store(_page(self, queryset, _managed_page(request)))

    def post(self, request):
        ctx = services.ensure_organization_context(self.acting_context)
        campaign = services.create_campaign(request.user, ctx, _validated(CampaignInput, request.data))
        return _managed(request, campaign, status=201)


class _ObjectView(APIView):
    acting_context_exempt = "autorisé d'après l'organisation détentrice de la campagne, jamais d'après l'en-tête"
    permission_classes = [permissions.IsAuthenticated]


class ManageDetailView(_ObjectView):
    http_method_names = ['get', 'patch', 'head', 'options']

    def get(self, request, pk):
        campaign, _ = services.get_managed_campaign(request.user, pk, services.CAP_VIEW)
        return _managed(request, campaign)

    def patch(self, request, pk):
        services.get_managed_campaign(request.user, pk, services.CAP_EDIT, services.CAP_WITHDRAW)
        values = _validated(CampaignInput, request.data, partial=True)
        return _managed(request, services.update_campaign(request.user, pk, values))


class PublishView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        services.get_managed_campaign(request.user, pk, services.CAP_CREATE)
        return _managed(request, services.publish(request.user, pk))


class CloseView(_ObjectView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        services.get_managed_campaign(request.user, pk, services.CAP_WITHDRAW)
        return _managed(request, services.close(request.user, pk))


class ManageDonationsView(_ObjectView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        campaign, _ = services.get_managed_campaign(request.user, pk, services.CAP_VIEW_DONORS)
        status = _status_filter(request, [value for value, _ in Donation.STATUS_CHOICES]) or Donation.CONFIRMED
        queryset = services.donations_of_campaign(campaign.pk, status)
        return no_store(_page(self, queryset, managed_donations))


# --- Personnel ---------------------------------------------------------------------------------------------------

class _StaffView(APIView):
    acting_context_exempt = "personnel : modération des campagnes, hors contexte (droit Django requis)"


class StaffListView(_StaffView):
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        services.ensure_staff(request.user)
        status = _status_filter(request, [value for value, _ in Campaign.STATUS_CHOICES])
        queryset = services.staff_queryset(status).order_by('-created_at', 'id')
        return no_store(_page(self, queryset, _managed_page(request)))


class StaffSuspendView(_StaffView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        services.ensure_staff(request.user)
        values = _validated(SuspendInput, request.data if isinstance(request.data, dict) else {})
        return _managed(request, services.staff_suspend(pk, request.user, values.get('reason_code', '')))


class StaffReinstateView(_StaffView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        return _managed(request, services.staff_reinstate(pk, request.user))


class StaffCloseView(_StaffView):
    http_method_names = ['post', 'options']

    def post(self, request, pk):
        return _managed(request, services.staff_close(pk, request.user))

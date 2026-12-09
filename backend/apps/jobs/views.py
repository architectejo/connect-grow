"""Vues des offres d'emploi (DEMO-E). Fines : tout le métier est dans `services.py`."""
from rest_framework import permissions, serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.common.pagination import StandardPagination
from apps.common.presentation import city_cards, iso, organization_cards
from apps.common.private_files import private_pdf_response

from . import services
from .models import JobApplication, JobOffer

CONTRACT_LABELS = dict(JobOffer.CONTRACT_CHOICES)
STATUS_LABELS = dict(JobApplication.STATUS_CHOICES)
EXEMPT_ORG = "autorisé d'après le rôle réel dans l'organisation du chemin ou de l'objet"
EXEMPT_CANDIDATE = "candidature toujours personnelle"


def _private(response):
    response['Cache-Control'] = 'private, no-store'
    return response


def _cv_url(application):
    return f'/api/v1/jobs/applications/{application.pk}/cv/' if application.cv else None


def serialize_offers(request, offers, *, detail=False, management=False):
    organizations = organization_cards(request, [o.organization_id for o in offers])
    cities = city_cards([o.city_id for o in offers])
    settings_row = services.get_settings() if detail or management else None
    rows = []
    for offer in offers:
        row = {
            'id': str(offer.pk), 'title': offer.title, 'contract_type': offer.contract_type,
            'contract_type_label': CONTRACT_LABELS[offer.contract_type],
            'organization': organizations[offer.organization_id], 'city': cities.get(offer.city_id),
            'deadline': iso(offer.deadline), 'status': offer.status, 'is_open': services.is_open(offer),
            'published_at': iso(offer.published_at),
        }
        if settings_row is not None:
            row.update({
                'description': offer.description, 'requirements_essential': offer.requirements_essential,
                'requirements_preferred': offer.requirements_preferred, 'salary_text': offer.salary_text,
                'application_form': {
                    'cv_max_mb': settings_row.cv_max_mb, 'message_max_length': settings_row.message_max_length,
                    'consent_version': settings_row.consent_version, 'consent_text': settings_row.consent_text,
                },
            })
        if management:
            row.update({
                'applications_count': offer.applications_count, 'created_at': iso(offer.created_at),
                'updated_at': iso(offer.updated_at),
            })
        rows.append(row)
    return rows


def serialize_my_applications(request, applications):
    organizations = organization_cards(request, [a.offer.organization_id for a in applications])
    return [{
        'id': str(a.pk),
        'offer': {
            'id': str(a.offer_id), 'title': a.offer.title, 'organization': organizations[a.offer.organization_id],
            'deadline': iso(a.offer.deadline), 'is_open': services.is_open(a.offer),
        },
        'status': a.status, 'status_label': STATUS_LABELS[a.status], 'message': a.message,
        'created_at': iso(a.applied_at), 'status_changed_at': iso(a.status_changed_at), 'cv_url': _cv_url(a),
    } for a in applications]


def serialize_received(applications):
    """Vue recruteur : nom du candidat, jamais son téléphone ni son e-mail (règle 10)."""
    names = services.candidate_names(applications)
    return [{
        'id': str(a.pk), 'candidate_name': names.get(a.candidate_id, "Compte supprimé"), 'message': a.message,
        'status': a.status, 'status_label': STATUS_LABELS[a.status], 'created_at': iso(a.applied_at),
        'status_changed_at': iso(a.status_changed_at), 'cv_url': _cv_url(a),
    } for a in applications]


def _paginated(view, request, queryset, serialize):
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    return paginator.get_paginated_response(serialize(page))


class OfferWriteSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    contract_type = serializers.ChoiceField(choices=JobOffer.CONTRACT_CHOICES)
    city_id = serializers.UUIDField(required=False, allow_null=True)
    description = serializers.CharField()
    requirements_essential = serializers.CharField(required=False, allow_blank=True)
    requirements_preferred = serializers.CharField(required=False, allow_blank=True)
    salary_text = serializers.CharField(required=False, allow_blank=True, max_length=120)
    deadline = serializers.DateTimeField()
    status = serializers.ChoiceField(choices=JobOffer.STATUS_CHOICES, required=False)


class ApplySerializer(serializers.Serializer):
    cv = serializers.FileField(allow_empty_file=False)
    message = serializers.CharField(required=False, allow_blank=True, default='')
    consent = serializers.BooleanField(required=False, default=False)


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[c for c in JobApplication.STATUS_CHOICES if c[0] != JobApplication.STATUS_WITHDRAWN],
    )


class PublicView(APIView):
    acting_context_exempt = "lecture publique"
    authentication_classes = []  # un jeton périmé ne casse pas la page publique
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']


class PublicOfferListView(PublicView):
    def get(self, request):
        params = request.query_params
        queryset = services.public_offers(
            search=params.get('search'), contract_type=params.get('contract_type'), city_id=params.get('city_id'),
            organization_id=params.get('organization') or params.get('organization_id'),
        )
        return _paginated(self, request, queryset, lambda page: serialize_offers(request, page))


class PublicOfferDetailView(PublicView):
    def get(self, request, offer_id):
        offer = services.get_public_offer(offer_id)
        return Response(serialize_offers(request, [offer], detail=True)[0])


class PrivateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = EXEMPT_ORG


class ApplyView(PrivateView):
    acting_context_exempt = EXEMPT_CANDIDATE
    parser_classes = [MultiPartParser]
    throttle_classes = [UserRateThrottle, ScopedRateThrottle]
    throttle_scope = 'recruitment_apply'

    def post(self, request, offer_id):
        body = ApplySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        application = services.apply(request.user, offer_id, **body.validated_data)
        return _private(Response(
            serialize_my_applications(request, [application])[0], status=status.HTTP_201_CREATED,
        ))


class MyApplicationForOfferView(PrivateView):
    acting_context_exempt = EXEMPT_CANDIDATE

    def get(self, request, offer_id):
        application = services.get_my_application(request.user.pk, offer_id)
        return _private(Response(serialize_my_applications(request, [application])[0]))


class MyApplicationsView(PrivateView):
    acting_context_exempt = EXEMPT_CANDIDATE

    def get(self, request):
        return _private(_paginated(
            self, request, services.my_applications(request.user.pk),
            lambda page: serialize_my_applications(request, page),
        ))


class WithdrawView(PrivateView):
    acting_context_exempt = EXEMPT_CANDIDATE

    def post(self, request, application_id):
        application = services.withdraw(request.user, application_id)
        return _private(Response(serialize_my_applications(request, [application])[0]))


class CvDownloadView(PrivateView):
    def get(self, request, application_id):
        application = services.get_cv_for_download(request.user, application_id)
        try:
            return private_pdf_response(application.cv, f'cv-{str(application.pk)[:8]}.pdf')
        except FileNotFoundError:
            raise services.application_not_found()


class ApplicationStatusView(PrivateView):
    def patch(self, request, application_id):
        body = StatusSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        application = services.set_application_status(request.user, application_id, body.validated_data['status'])
        return _private(Response(serialize_received([application])[0]))


class OrganizationOffersView(PrivateView):
    def get(self, request, org_id):
        queryset = services.organization_offers(request.user, org_id)
        return _private(_paginated(
            self, request, queryset, lambda page: serialize_offers(request, page, management=True),
        ))

    def post(self, request, org_id):
        body = OfferWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        offer = services.create_offer(request.user, org_id, body.validated_data)
        return _private(Response(
            serialize_offers(request, [offer], management=True)[0], status=status.HTTP_201_CREATED,
        ))


class OrganizationOfferDetailView(PrivateView):
    http_method_names = ['get', 'patch', 'delete', 'head', 'options']

    def get(self, request, org_id, offer_id):
        offer = services.get_organization_offer(request.user, org_id, offer_id)
        return _private(Response(serialize_offers(request, [offer], management=True)[0]))

    def patch(self, request, org_id, offer_id):
        body = OfferWriteSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        offer = services.update_offer(request.user, org_id, offer_id, body.validated_data)
        return _private(Response(serialize_offers(request, [offer], management=True)[0]))

    def delete(self, request, org_id, offer_id):
        services.delete_offer(request.user, org_id, offer_id)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


class OfferApplicationsView(PrivateView):
    def get(self, request, org_id, offer_id):
        queryset = services.offer_applications(
            request.user, org_id, offer_id, request.query_params.get('status'),
        )
        return _private(_paginated(self, request, queryset, serialize_received))

"""Vues des appels d'offres (DEMO-E). Fines : tout le métier, dont le scellement, est dans `services.py`."""
from decimal import Decimal

from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from rest_framework import permissions, serializers, status
from rest_framework.exceptions import NotAcceptable
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.parsers import MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from apps.common.pagination import StandardPagination
from apps.common.presentation import category_cards, city_cards, iso, organization_cards
from apps.common.private_files import private_pdf_bytes_response
from apps.identity.services import ActingContextMixin

from . import services
from .models import Tender, TenderSubmission

EXEMPT_ORG = "autorisé d'après le rôle réel dans l'organisation du chemin ou de l'objet"


def _private(response):
    response['Cache-Control'] = 'private, no-store'
    return response


def _paginated(view, request, queryset, serialize):
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    return paginator.get_paginated_response(serialize(page))


def _document_url(submission):
    return f'/api/v1/tenders/submissions/{submission.pk}/document/'


def serialize_tenders(request, tenders, *, detail=False, management=False):
    organizations = organization_cards(request, [t.organization_id for t in tenders])
    cities = city_cards([t.city_id for t in tenders])
    categories = category_cards([t.category_id for t in tenders])
    settings_row = services.get_settings() if detail or management else None
    winners = services.winner_names(tenders) if settings_row is not None else {}
    rows = []
    for tender in tenders:
        state = services.effective_status(tender)
        row = {
            'id': str(tender.pk), 'reference': tender.reference, 'title': tender.title,
            'organization': organizations[tender.organization_id],
            'category': categories.get(tender.category_id), 'city': cities.get(tender.city_id),
            'closes_at': iso(tender.closes_at), 'status': state, 'is_open': state == Tender.STATUS_PUBLISHED,
            'submission_mode': tender.submission_mode, 'published_at': iso(tender.created_at),
        }
        if settings_row is not None:
            row.update({
                'description': tender.description, 'conditions': tender.conditions,
                'offline_instructions': tender.offline_instructions, 'awarded_to': winners.get(tender.pk),
                'submission_form': {
                    'document_max_mb': settings_row.document_max_mb,
                    'note_max_length': settings_row.note_max_length,
                    'currencies': [code for code, _ in TenderSubmission.CURRENCY_CHOICES],
                },
            })
        if management:
            row.update({
                'submissions_count': tender.submissions_count, 'sealed': services.is_sealed(tender),
                'opened_at': iso(tender.opened_at), 'created_at': iso(tender.created_at),
            })
        rows.append(row)
    return rows


def _content_fields(content):
    """Montant, devise et note ; `unreadable: true` et valeurs nulles si la soumission ne se déchiffre pas (la liste
    reste servie, le téléchargement individuel répond 503 `submission_unreadable`)."""
    if content is None:
        return {'amount': None, 'currency': None, 'note': None, 'unreadable': True}
    return {
        'amount': f"{content['amount']:.2f}", 'currency': content['currency'], 'note': content['note'],
        'unreadable': False,
    }


def serialize_own_submissions(request, submissions):
    """Vue du soumissionnaire (accusé de réception)."""
    organizations = organization_cards(request, [s.tender.organization_id for s in submissions])
    contents = services.own_contents(request.user, submissions)
    return [{
        'id': str(s.pk), 'receipt_reference': s.receipt_reference,
        'tender': {
            'id': str(s.tender_id), 'reference': s.tender.reference, 'title': s.tender.title,
            'organization': organizations[s.tender.organization_id], 'closes_at': iso(s.tender.closes_at),
            'status': services.effective_status(s.tender),
        },
        **_content_fields(contents[s.pk]), 'submitted_at': iso(s.submitted_at),
        'document_sha256': s.document_sha256, 'document_url': _document_url(s),
        'is_awarded': s.tender.awarded_submission_id == s.pk,
    } for s in submissions]


def serialize_received(user, tender, submissions):
    names = services.bidder_names(submissions)
    contents = services.received_contents(user, tender, submissions)
    return [{
        'id': str(s.pk), 'receipt_reference': s.receipt_reference,
        'bidder': {
            'context_type': s.bidder_context_type, 'context_id': str(s.bidder_context_id), 'name': names[s.pk],
        },
        **_content_fields(contents[s.pk]), 'submitted_at': iso(s.submitted_at),
        'document_sha256': s.document_sha256, 'document_url': _document_url(s),
        'is_awarded': tender.awarded_submission_id == s.pk,
    } for s in submissions]


class TenderWriteSerializer(serializers.Serializer):
    reference = serializers.CharField(max_length=50)
    title = serializers.CharField(max_length=150)
    category_id = serializers.UUIDField(required=False, allow_null=True)
    city_id = serializers.UUIDField(required=False, allow_null=True)
    description = serializers.CharField()
    conditions = serializers.CharField(required=False, allow_blank=True)
    submission_mode = serializers.ChoiceField(choices=Tender.MODE_CHOICES, required=False)
    offline_instructions = serializers.CharField(required=False, allow_blank=True, max_length=500)
    closes_at = serializers.DateTimeField()


class SubmissionSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal('0.01'))
    currency = serializers.ChoiceField(choices=TenderSubmission.CURRENCY_CHOICES)
    document = serializers.FileField(allow_empty_file=False)
    note = serializers.CharField(required=False, allow_blank=True, default='')


class AwardSerializer(serializers.Serializer):
    submission_id = serializers.UUIDField()
    publish_winner = serializers.BooleanField(required=False, default=False)


class PublicView(APIView):
    acting_context_exempt = "lecture publique"
    authentication_classes = []  # un jeton périmé ne casse pas la page publique
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']


class PublicTenderListView(PublicView):
    def get(self, request):
        params = request.query_params
        queryset = services.public_tenders(
            search=params.get('search'), category_id=params.get('category_id'), city_id=params.get('city_id'),
            organization_id=params.get('organization') or params.get('organization_id'),
            include_closed=params.get('include_closed', '').lower() == 'true',
        )
        return _paginated(self, request, queryset, lambda page: serialize_tenders(request, page))


class PublicTenderDetailView(PublicView):
    def get(self, request, tender_id):
        tender = services.get_public_tender(tender_id)
        return Response(serialize_tenders(request, [tender], detail=True)[0])


class PrivateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = EXEMPT_ORG


@method_decorator(sensitive_post_parameters('amount', 'currency', 'note'), name='dispatch')  # rapports d'erreur
class SubmitView(ActingContextMixin, PrivateView):
    parser_classes = [MultiPartParser]
    throttle_classes = [UserRateThrottle, ScopedRateThrottle]
    throttle_scope = 'recruitment_apply'

    def post(self, request, tender_id):
        ctx = self.acting_context
        services.authorize_bidder(ctx)
        body = SubmissionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        submission, created = services.submit(request.user, ctx, tender_id, **body.validated_data)
        return _private(Response(
            serialize_own_submissions(request, [submission])[0],
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        ))


class MySubmissionView(ActingContextMixin, PrivateView):
    http_method_names = ['get', 'delete', 'head', 'options']

    def get(self, request, tender_id):
        submission = services.get_my_submission(request.user, self.acting_context, tender_id)
        return _private(Response(serialize_own_submissions(request, [submission])[0]))

    def delete(self, request, tender_id):
        services.withdraw_submission(request.user, self.acting_context, tender_id)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


class MySubmissionsView(ActingContextMixin, PrivateView):
    def get(self, request):
        queryset = services.my_submissions(request.user, self.acting_context)
        return _private(_paginated(
            self, request, queryset, lambda page: serialize_own_submissions(request, page),
        ))


class DocumentContentNegotiation(DefaultContentNegotiation):
    """Le document est servi par une réponse Django (PDF), hors du rendu DRF ; seules les erreurs passent par un rendu
    (JSON). Un client qui n'accepte que `application/pdf` ne doit pas recevoir 406 avant l'exécution de la vue : sans
    rendu correspondant, repli sur JSON pour les erreurs."""

    def select_renderer(self, request, renderers, format_suffix=None):
        try:
            return super().select_renderer(request, renderers, format_suffix)
        except NotAcceptable:
            return renderers[0], renderers[0].media_type


class DocumentDownloadView(PrivateView):
    renderer_classes = [JSONRenderer]  # erreurs (401, 403, 404, 503) toujours en JSON
    content_negotiation_class = DocumentContentNegotiation

    def get(self, request, submission_id):
        try:
            submission, content = services.download_document(request.user, submission_id)
            return private_pdf_bytes_response(content, f'{submission.receipt_reference}.pdf')
        except FileNotFoundError:
            raise services.submission_not_found()


def _managed(request, tender):
    return _private(Response(serialize_tenders(request, [tender], management=True)[0]))


class OrganizationTendersView(PrivateView):
    def get(self, request, org_id):
        queryset = services.organization_tenders(request.user, org_id)
        return _private(_paginated(
            self, request, queryset, lambda page: serialize_tenders(request, page, management=True),
        ))

    def post(self, request, org_id):
        body = TenderWriteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        tender = services.create_tender(request.user, org_id, body.validated_data)
        return _private(Response(
            serialize_tenders(request, [tender], management=True)[0], status=status.HTTP_201_CREATED,
        ))


class OrganizationTenderDetailView(PrivateView):
    http_method_names = ['get', 'patch', 'head', 'options']

    def get(self, request, org_id, tender_id):
        return _managed(request, services.get_organization_tender(request.user, org_id, tender_id))

    def patch(self, request, org_id, tender_id):
        body = TenderWriteSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        return _managed(request, services.update_tender(request.user, org_id, tender_id, body.validated_data))


class CancelTenderView(PrivateView):
    def post(self, request, org_id, tender_id):
        return _managed(request, services.cancel_tender(request.user, org_id, tender_id))


class AwardTenderView(PrivateView):
    def post(self, request, org_id, tender_id):
        body = AwardSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _managed(request, services.award(request.user, org_id, tender_id, **body.validated_data))


class ReceivedSubmissionsView(PrivateView):
    def get(self, request, org_id, tender_id):
        tender, queryset = services.received_submissions(request.user, org_id, tender_id)
        return _private(_paginated(self, request, queryset, lambda page: serialize_received(request.user, tender, page)))

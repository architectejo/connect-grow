"""Endpoints des nominations d'un administrateur principal (L1-01-B9 ; ADR 0010 D5, §9 ; contrat d'API L1-01 §7.3).
Vues fines : la logique est dans `governance.py`, exposé par `identity.services`.

L'en-tête `X-Context` est ignoré (organisation désignée par le chemin ; autorisation d'après le rôle réel du compte
dans CETTE organisation, sous verrou dans le service). Toute réponse est `Cache-Control: private, no-store`. Aucune
réponse ne contient de téléphone, d'e-mail, de nom complet ni d'identifiant de compte : seulement des noms abrégés.
Le niveau d'assurance n'est renvoyé qu'au personnel Vérification (routes `staff/`).
"""
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_serializer
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.pagination import StandardPagination

from . import governance
from .models import PrimaryAdminNomination
from .services import (
    accept_primary_admin_nomination, cancel_primary_admin_nomination, create_primary_admin_nomination,
    decline_primary_admin_nomination, effective_nomination_status, list_nominations_for_review,
    list_primary_admin_nominations, public_display_name, review_primary_admin_nomination,
    reviewer_conflict_organization_ids,
)
from .throttles import (
    NominationCreateOrgThrottle, OrganizationSensitiveThrottle, OrganizationWriteThrottle, StaffReviewThrottle,
)
from .views_organizations import EXEMPT_REASON, _body, _iso, _private

STAFF_EXEMPT_REASON = "personnel Vérification : décision hors contexte vendeur (ADR 0010 §9.1)"
_STATUSES = [value for value, _ in PrimaryAdminNomination.STATUS_CHOICES]


# --- Schémas OpenAPI (composants définis une fois) ----------------------------------------------------------------

@extend_schema_serializer(component_name='NominationTarget')
class NominationTargetSchemaSerializer(serializers.Serializer):
    membership_id = serializers.UUIDField()
    display_name = serializers.CharField()


@extend_schema_serializer(component_name='PrimaryAdminNomination')
class NominationSchemaSerializer(serializers.Serializer):
    """Objet `PrimaryAdminNomination` (contrat §7.3, clés exactes) + `is_mine` (ajout additif, Q-D2-4 de la
    spécification d'écran : « Proposé(e) par vous »)."""

    nomination_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=governance.KINDS)
    status = serializers.ChoiceField(choices=_STATUSES)
    target = NominationTargetSchemaSerializer()
    initiated_by_display_name = serializers.CharField(allow_null=True)
    initiator_new_role = serializers.ChoiceField(choices=governance.TRANSFER_SELF_ROLES, allow_null=True)
    requires_review = serializers.BooleanField()
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    decided_at = serializers.DateTimeField(allow_null=True)
    is_target_me = serializers.BooleanField()
    is_mine = serializers.BooleanField()
    can_cancel = serializers.BooleanField()


@extend_schema_serializer(component_name='NominationOrganization')
class NominationOrganizationSchemaSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    org_type = serializers.CharField()
    assurance_level = serializers.ChoiceField(choices=governance.ASSURANCE_LEVELS)


@extend_schema_serializer(component_name='StaffPrimaryAdminNomination')
class StaffNominationSchemaSerializer(NominationSchemaSerializer):
    organization = NominationOrganizationSchemaSerializer()
    # Vrai si l'appelant est en conflit d'intérêts sur ce dossier (il ne peut pas en décider, revue S4).
    reviewer_conflict = serializers.BooleanField()


def _page_schema(name, item):
    return extend_schema_serializer(component_name=name)(type(name + 'Serializer', (serializers.Serializer,), {
        'count': serializers.IntegerField(),
        'next': serializers.URLField(allow_null=True),
        'previous': serializers.URLField(allow_null=True),
        'results': item(many=True),
    }))


NominationPageSchema = _page_schema('PrimaryAdminNominationPage', NominationSchemaSerializer)
StaffNominationPageSchema = _page_schema('StaffPrimaryAdminNominationPage', StaffNominationSchemaSerializer)


@extend_schema_serializer(component_name='PrimaryAdminNominationCreate')
class NominationCreateSchemaSerializer(serializers.Serializer):
    membership_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=governance.KINDS)
    my_new_role = serializers.ChoiceField(choices=governance.TRANSFER_SELF_ROLES, required=False, allow_null=True)
    confirm = serializers.BooleanField()
    password = serializers.CharField(write_only=True)


@extend_schema_serializer(component_name='PrimaryAdminNominationAccept')
class NominationAcceptSchemaSerializer(serializers.Serializer):
    confirm = serializers.BooleanField()


@extend_schema_serializer(component_name='PrimaryAdminNominationDecision')
class NominationDecisionSchemaSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=governance.DECISIONS)
    reason_code = serializers.ChoiceField(choices=governance.REVIEW_REASONS)


# --- Sérialisation ----------------------------------------------------------------------------------------------

def serialize_nomination(nomination, actor, now, listing=None):
    """`PrimaryAdminNomination` (contrat §7.3) : statut EFFECTIF ; noms abrégés seulement ; `target.membership_id`
    peut désigner une appartenance terminée. `can_cancel` d'après la liste (`NominationList`), faux sans elle."""
    target_user = nomination.target_membership.user if nomination.target_membership_id else None
    initiator = nomination.initiated_by
    return {
        'nomination_id': str(nomination.pk),
        'kind': nomination.kind,
        'status': effective_nomination_status(nomination, now),
        'target': {
            'membership_id': str(nomination.target_membership_id),
            'display_name': public_display_name(target_user.full_name) if target_user is not None else '',
        },
        'initiated_by_display_name': public_display_name(initiator.full_name) if initiator is not None else None,
        'initiator_new_role': (
            nomination.initiator_new_role or None if nomination.kind == governance.KIND_TRANSFER else None
        ),
        'requires_review': bool(nomination.requires_review),
        'created_at': _iso(nomination.created_at),
        'expires_at': _iso(nomination.expires_at),
        'decided_at': _iso(nomination.closed_at),
        'is_target_me': actor is not None and nomination.target_user_id == actor.pk,
        'is_mine': actor is not None and nomination.initiated_by_id == actor.pk,
        'can_cancel': listing.can_cancel(nomination, now) if listing is not None else False,
    }


def serialize_staff_nomination(nomination, now, staff, conflict_organization_ids):
    """Élément de la file Vérification : objet de base (sans drapeaux propres à un membre) + organisation (avec son
    niveau d'assurance, réservé au personnel) + `reviewer_conflict` (l'appelant ne peut pas décider de ce dossier)."""
    organization = nomination.organization
    conflict = nomination.organization_id in conflict_organization_ids or staff.pk in (
        nomination.initiated_by_id, nomination.target_user_id,
    )
    return {
        'reviewer_conflict': conflict,
        **serialize_nomination(nomination, None, now),
        'organization': {
            'id': str(organization.pk), 'name': organization.name, 'org_type': organization.org_type,
            'assurance_level': organization.assurance_level,
        },
    }


def _serialize_for_member(request, pk, nomination):
    """Objet renvoyé après une action de membre : `can_cancel` recalculé pour l'appelant (une requête de liste)."""
    listing = list_primary_admin_nominations(request.user, pk, governance.LIST_OPEN)
    return serialize_nomination(nomination, request.user, timezone.now(), listing)


# --- Vues d'organisation --------------------------------------------------------------------------------------------

@method_decorator(sensitive_post_parameters('password'), name='dispatch')
class OrganizationNominationsView(APIView):
    """`GET` (liste paginée, `?status=open|closed`) et `POST` (création) des nominations d'un administrateur principal
    (contrat §7.3.1, §7.3.2)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    # `org_sensitive` ne compte que les POST ; le quota par organisation est compté après l'autorisation.
    throttle_classes = [OrganizationSensitiveThrottle]
    http_method_names = ['get', 'post', 'head', 'options']

    @extend_schema(
        operation_id='organizations_primary_admin_nominations_list', responses=NominationPageSchema,
        parameters=[
            OpenApiParameter('status', str, required=False, enum=[governance.LIST_OPEN, governance.LIST_CLOSED]),
            OpenApiParameter('page', int, required=False), OpenApiParameter('page_size', int, required=False),
        ],
        description=(
            "Nominations de l'organisation (`org.view_internal`). Administrateur principal et administrateur : toutes ; "
            "autres rôles : seulement celles qui les visent. `open` (défaut) ou `closed`."
        ),
    )
    def get(self, request, pk):
        listing = list_primary_admin_nominations(request.user, pk, request.query_params.get('status'))
        paginator = StandardPagination()
        page = paginator.paginate_queryset(listing.queryset, request, view=self)
        now = timezone.now()
        return _private(paginator.get_paginated_response(
            [serialize_nomination(nomination, request.user, now, listing) for nomination in page],
        ))

    @extend_schema(
        operation_id='organizations_primary_admin_nominations_create', request=NominationCreateSchemaSerializer,
        responses={201: NominationSchemaSerializer},
        description=(
            "Propose un membre comme administrateur principal (`PROMOTE`) ou à la place de l'appelant (`TRANSFER`, "
            "`my_new_role` obligatoire). Appelant : administrateur principal effectif ; `confirm` et `password`. Aucun "
            "rôle ne change avant l'acceptation (et la revue Vérification en organisation renforcée). Erreurs : "
            "403 `DENY_*`, `reauthentication_failed` ; 404 `member_not_found` ; 400 `invalid_nomination`, "
            "`user_unavailable`, `confirmation_required`, `password_required`, champs `kind`, `my_new_role` ; "
            "409 `nomination_already_open` ; 429."
        ),
    )
    def post(self, request, pk):
        data = _body(request)
        org_quota = NominationCreateOrgThrottle()
        nomination = create_primary_admin_nomination(
            request.user, pk, data.get('membership_id'), data.get('kind'), my_new_role=data.get('my_new_role'),
            confirm=data.get('confirm') is True, password=data.get('password'),
            after_authorization=lambda: org_quota.enforce(request, self),
        )
        return _private(Response(_serialize_for_member(request, pk, nomination), status=status.HTTP_201_CREATED))


class _NominationActionView(APIView):
    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OrganizationWriteThrottle]
    http_method_names = ['post', 'options']


class OrganizationNominationAcceptView(_NominationActionView):
    """`POST …/primary-admin-nominations/<uuid>/accept/` : la cible accepte (`{"confirm": true}`)."""

    @extend_schema(
        operation_id='organizations_primary_admin_nominations_accept', request=NominationAcceptSchemaSerializer,
        responses=NominationSchemaSerializer,
        description=(
            "La personne proposée accepte. `status = COMPLETED` (elle est administrateur principal dès la requête "
            "suivante) ou `PENDING_REVIEW` (organisation à vérification renforcée : aucun rôle ne change avant la "
            "décision de l'équipe Vérification). Erreurs : 404 `nomination_not_found` ; 409 `nomination_not_pending`, "
            "`last_owner`, `last_effective_owner` ; 400 `confirmation_required` ; 403 `DENY_*` ; 429."
        ),
    )
    def post(self, request, pk, nomination_id):
        data = _body(request)
        nomination = accept_primary_admin_nomination(
            request.user, pk, nomination_id, confirm=data.get('confirm') is True,
        )
        return _private(Response(_serialize_for_member(request, pk, nomination)))


class OrganizationNominationDeclineView(_NominationActionView):
    """`POST …/primary-admin-nominations/<uuid>/decline/` : la cible refuse."""

    @extend_schema(
        operation_id='organizations_primary_admin_nominations_decline', request=None, responses={204: None},
    )
    def post(self, request, pk, nomination_id):
        decline_primary_admin_nomination(request.user, pk, nomination_id)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


class OrganizationNominationCancelView(_NominationActionView):
    """`POST …/primary-admin-nominations/<uuid>/cancel/` : l'initiateur ou un administrateur principal annule."""

    @extend_schema(
        operation_id='organizations_primary_admin_nominations_cancel', request=None, responses={204: None},
    )
    def post(self, request, pk, nomination_id):
        cancel_primary_admin_nomination(request.user, pk, nomination_id)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


# --- Personnel Vérification ---------------------------------------------------------------------------------------

class StaffNominationsView(APIView):
    """`GET staff/primary-admin-nominations/?status=PENDING_REVIEW` : file de l'équipe Vérification (permission
    `identity.review_primaryadminnomination`, contrôlée par le service ; `is_staff` ne suffit pas)."""

    acting_context_exempt = STAFF_EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    @extend_schema(
        operation_id='staff_primary_admin_nominations_list', responses=StaffNominationPageSchema,
        parameters=[
            OpenApiParameter('status', str, required=False, enum=_STATUSES),
            OpenApiParameter('page', int, required=False), OpenApiParameter('page_size', int, required=False),
        ],
    )
    def get(self, request):
        queryset = list_nominations_for_review(request.user, request.query_params.get('status'))
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        now = timezone.now()
        conflicts = reviewer_conflict_organization_ids(request.user)
        return _private(paginator.get_paginated_response(
            [serialize_staff_nomination(nomination, now, request.user, conflicts) for nomination in page],
        ))


class StaffNominationDecisionView(APIView):
    """`POST staff/primary-admin-nominations/<uuid>/decision/` : décision de l'équipe Vérification (hors conflit
    d'intérêts)."""

    acting_context_exempt = STAFF_EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [StaffReviewThrottle]
    http_method_names = ['post', 'options']

    @extend_schema(
        operation_id='staff_primary_admin_nominations_decision', request=NominationDecisionSchemaSerializer,
        responses=StaffNominationSchemaSerializer,
        description=(
            "Décision sur une nomination `PENDING_REVIEW`. Erreurs : 403 `DENY_PERMISSION` (permission absente ou "
            "conflit d'intérêts) ; 404 `nomination_not_found` ; 409 `nomination_not_pending`, `last_owner`, "
            "`last_effective_owner` ; 400 `decision`, `reason_code`, `user_unavailable` ; 429."
        ),
    )
    def post(self, request, nomination_id):
        data = _body(request)
        nomination = review_primary_admin_nomination(
            request.user, nomination_id, data.get('decision'), data.get('reason_code'),
        )
        return _private(Response(serialize_staff_nomination(
            nomination, timezone.now(), request.user, reviewer_conflict_organization_ids(request.user),
        )))


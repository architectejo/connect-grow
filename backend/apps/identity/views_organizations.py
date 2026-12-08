"""Endpoints des organisations (ADR 0006, 9.2 et 17.2). Vues fines : la logique est dans `organizations.py` et
`organization_reads.py`, exposés par `identity.services`.

L'en-tête `X-Context` est IGNORÉ ici (ADR 6.4) :
- la création est toujours faite par le compte (le créateur devient administrateur principal) ;
- les routes `organizations/<id>/…` désignent l'organisation par leur chemin ; l'autorisation se fait par objet,
  d'après le rôle réel du compte dans CETTE organisation (jamais d'après l'en-tête), dans le service, sous verrou
  pour les écritures ;
- la liste publique et `limits/` n'ont pas de contexte.

Données personnelles (règle 10) : jamais de téléphone, d'e-mail ni de nom complet de membre ; le NIF n'est dans
aucune réponse publique (seulement dans le détail interne, réservé aux membres).
"""
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_serializer, inline_serializer
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.fields import DateTimeField
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from apps.common.pagination import StandardPagination
from apps.common.utils import parse_uuid
from apps.geo import services as geo_services

from . import capabilities
from .services import (
    CLOSURE_REASONS, FALLBACK_REQUIRED_ACTION, cancel_closure, change_role, create_organization_ex, get_active_role,
    get_category_ids_by_organization,
    cancel_name_change_request, create_name_change_request, get_open_name_change_id, list_name_change_requests,
    get_internal_verification, get_organization_for_member, get_organization_governance, get_organization_limits,
    get_verification_data, get_restriction_summary, is_action_realizable, is_name_locked, lifecycle_block, legacy_status,
    role_sees_origin,
    leave_organization, list_members, list_restrictions_for_members, presented_status, public_display_name,
    public_organizations_queryset, remove_member, request_closure, resume_organization,
    sole_effective_owner_id, update_organization,
)
from .throttles import (
    OrganizationCreateBurstThrottle, OrganizationCreateThrottle, OrganizationListThrottle, OrganizationSensitiveThrottle,
    OrganizationWriteThrottle,
)

EXEMPT_REASON = (
    "organisation : création par le compte et autorisation par objet dans le service ; "
    "ignore X-Context (ADR 0006 §6.4)"
)
_ISO = DateTimeField()

CREATE_FIELDS = ('name', 'org_type', 'description', 'nif', 'category_ids', 'city_id', 'commune_id', 'logo')
# `org_type` est lu pour être refusé explicitement (400 `org_type_immutable`).
UPDATE_FIELDS = ('name', 'legal_name', 'org_type', 'description', 'nif', 'category_ids', 'city_id', 'commune_id', 'logo')


def _iso(value):
    return _ISO.to_representation(value) if value else None


def _private(response):
    response['Cache-Control'] = 'private, no-store'
    return response


def _logo_url(request, organization):
    return request.build_absolute_uri(organization.logo.url) if organization.logo else None


def _uuid_or_raw(value):
    """Vide -> None ; UUID valide -> UUID ; autre valeur conservée telle quelle pour que la validation du
    service la refuse (`unknown_city`, `unknown_commune`)."""
    if value is None or value == '':
        return None
    return parse_uuid(value) or value


def _extract(request, fields):
    """Champs présents du corps, JSON ou multipart ; les champs inconnus (`id`, `status`, `my_role`…) sont
    ignorés. Un `logo` vide (multipart) équivaut à `null` (retrait)."""
    data = request.data
    if not hasattr(data, 'keys'):
        raise serializers.ValidationError({'non_field_errors': ["Corps de requête invalide."]})
    values = {}
    for key in fields:
        if key not in data:
            continue
        if key == 'category_ids' and hasattr(data, 'getlist'):
            value = [item for item in data.getlist(key) if item != '']
        else:
            value = data[key]
        if key in ('city_id', 'commune_id'):
            value = _uuid_or_raw(value)
        elif key == 'logo' and value == '':
            value = None
        values[key] = value
    return values


def serialize_internal(request, organization, role):
    """`OrganizationInternal` (ADR 9.2) : détail réservé aux membres actifs."""
    verification = get_internal_verification(organization)
    category_ids = get_category_ids_by_organization([organization]).get(organization.pk, [])
    return {
        'id': str(organization.pk), 'name': organization.name, 'org_type': organization.org_type,
        'description': organization.description, 'logo': _logo_url(request, organization),
        # Minimisation (règle 10) : le NIF n'est lu que par les rôles qui peuvent le modifier.
        'nif': organization.nif if 'org.edit_profile' in capabilities.capabilities_for_role(role) else None,
        # Dénomination légale (L1-20-B5) : minimisée comme le NIF (rôles qui peuvent modifier le profil).
        'legal_name': organization.legal_name if 'org.edit_profile' in capabilities.capabilities_for_role(role) else None,
        'city_id': str(organization.city_id) if organization.city_id else None,
        'commune_id': str(organization.commune_id) if organization.commune_id else None,
        'category_ids': [str(c) for c in category_ids],
        # `status` : DÉPRÉCIÉ et DÉRIVÉ (contrat L1-17 §1.1), retiré par L1-19-B2 ; le front lit `lifecycle`/`restrictions`.
        'status': legacy_status(organization), 'created_at': _iso(organization.created_at),
        'lifecycle': _lifecycle(organization, role),
        'restrictions': get_restriction_summary(organization),
        'restricted_capabilities': capabilities.restricted_capabilities(
            role, capabilities.ORGANIZATION_SCOPE, organization.active_restriction_measures,
        ),
        'name_locked': is_name_locked(organization),
        # Demande de changement de nom (L1-20-B5) : seulement pour les rôles qui peuvent la demander.
        'name_change': (
            {'open_request_id': _uuid_str(get_open_name_change_id(organization))}
            if capabilities.role_has_capability(role, 'org.request_name_change') else None
        ),
        'my_role': role, 'capabilities': capabilities.capabilities_for_role(role),
        'migrated_from_business': organization.legacy_business_profile_id is not None,
        'governance': get_organization_governance(organization),
        'verification': {
            'required': verification['required'],
            'verified_claims': [_claim(c) for c in verification['verified_claims']],
            'summary': verification['summary'],
        },
    }


def _uuid_str(value):
    return str(value) if value else None


def _lifecycle(organization, role):
    """Objet `Lifecycle` (contrat L1-17 §0.2) ; `origin` seulement pour les détenteurs de `org.view_restrictions`."""
    block = lifecycle_block(organization, include_origin=role_sees_origin(role))
    return {**block, 'since': _iso(block['since']), 'closure_effective_at': _iso(block['closure_effective_at'])}


def _claim(claim):
    return {
        'code': claim['code'], 'label': claim['label'], 'scope': claim.get('scope', ''),
        'verified_at': _iso(claim['verified_at']), 'expires_at': _iso(claim.get('expires_at')),
    }


def serialize_public(request, organization, category_ids, verification):
    """Élément de la liste publique : liste blanche stricte (règle 10). Jamais `nif`, `status`, `is_verified`,
    téléphone, e-mail, adresse exacte, membres ni créateur."""
    return {
        'id': str(organization.pk), 'name': organization.name, 'org_type': organization.org_type,
        'description': organization.description, 'logo': _logo_url(request, organization),
        'city_id': str(organization.city_id) if organization.city_id else None,
        'commune_id': str(organization.commune_id) if organization.commune_id else None,
        'category_ids': [str(c) for c in category_ids],
        'verified_claims': [_claim(c) for c in verification['verified_claims']],
        'verification_summary': verification['summary'],
        'member_since': _iso(organization.created_at),
    }


class OrganizationViewSet(viewsets.ViewSet):
    """`GET organizations/` (public, paginé) et `POST organizations/` (création, authentifié)."""

    acting_context_exempt = EXEMPT_REASON

    def get_throttles(self):
        """Défauts du projet (anonyme/utilisateur) + les throttles propres à l'action : lecture publique par IP
        pour `list` ; pour `create`, quota journalier et quota en rafale par compte (ADR 0010 §9.3)."""
        if self.action == 'list':
            specific = [OrganizationListThrottle]
        else:
            specific = [OrganizationCreateThrottle, OrganizationCreateBurstThrottle]
        return [throttle() for throttle in [*api_settings.DEFAULT_THROTTLE_CLASSES, *specific]]

    def get_permissions(self):
        if self.action == 'list':
            return [permissions.AllowAny()]
        return [permissions.IsAuthenticated()]

    def list(self, request):
        paginator = StandardPagination()
        queryset = public_organizations_queryset(request.query_params)
        distances = None
        if geo_services.is_near_coordinates(request.query_params):
            # « Près de moi » (L1-10) : consentement exigé ; tri par distance, distance arrondie seulement.
            near = geo_services.parse_near(request.query_params, request.user)
            distances = geo_services.nearby(geo_services.TARGET_ORGANIZATION, near)
            found = {org.pk: org for org in queryset.filter(pk__in=list(distances))}
            queryset = [found[pk] for pk in distances if pk in found]
        page = paginator.paginate_queryset(queryset, request, view=self)
        categories = get_category_ids_by_organization(page)
        verification = get_verification_data(page)
        results = []
        for org in page:
            row = serialize_public(request, org, categories.get(org.pk, []), verification[org.pk])
            if distances is not None:
                row['distance_km'] = distances.get(org.pk)
            results.append(row)
        return paginator.get_paginated_response(results)

    @extend_schema(
        operation_id='organizations_create',
        description=(
            "Crée une organisation dont l'appelant devient administrateur principal (201 + `OrganizationInternal`, "
            "dont `governance`). Une création retenue en revue par l'équipe Connecte+ répond aussi 201. "
            "Erreurs : 400 par champ ; 403 `phone_verification_required`, `DENY_SECURITY` ; "
            "409 `account_review_required` (refus neutre, sans valeur) ; 429 (`org_create`, `org_create_burst`, "
            "`Retry-After`, message générique)."
        ),
    )
    def create(self, request):
        # Un champ absent vaut `None` : le service le refuse par un 400 (jamais une erreur 500 sur un corps vide).
        values = {'name': None, 'org_type': None, **_extract(request, CREATE_FIELDS)}
        organization, created = create_organization_ex(request.user, **values)
        if created:
            OrganizationCreateBurstThrottle().record(request, self)  # quota en rafale : créations effectives seules
        return _private(Response(
            serialize_internal(request, organization, capabilities.ROLE_OWNER), status=status.HTTP_201_CREATED,
        ))


LIMITS_SCHEMA = inline_serializer('OrganizationLimits', fields={
    'max_categories_per_context': serializers.IntegerField(),
    'name_min_length': serializers.IntegerField(),
    'name_max_length': serializers.IntegerField(),
    'description_max_length': serializers.IntegerField(),
    'invitation_ttl_days': serializers.IntegerField(),
    'max_pending_invitations': serializers.IntegerField(),
    'closure_delay_days': serializers.IntegerField(),
})


class OrganizationLimitsView(APIView):
    """`GET organizations/limits/` : limites lues dans les réglages (le front ne code aucune limite). Aucun seuil
    anti-abus (plafond technique, revue de création) n'y figure : contrat §7.5, Q22."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(operation_id='organizations_limits', responses=LIMITS_SCHEMA)
    def get(self, request):
        return _private(Response(get_organization_limits()))


class OrganizationDetailView(APIView):
    """`PATCH organizations/<uuid>/` : identité de l'organisation (`org.edit_profile`)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OrganizationWriteThrottle]
    http_method_names = ['patch', 'options']

    def patch(self, request, pk):
        organization = update_organization(request.user, pk, **_extract(request, UPDATE_FIELDS))
        return _private(Response(serialize_internal(request, organization, get_active_role(request.user.pk, organization.pk))))


class OrganizationInternalView(APIView):
    """`GET organizations/<uuid>/internal/` : détail interne (membre actif, `org.view_internal`). Non-membre :
    `DENY_RELATION` ; suspendue : `DENY_SECURITY` ; archivée : `DENY_OBJECT_STATE`."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        description=(
            "`OrganizationInternal`. `governance` est servi à tous les rôles : `primary_admin_state` (`OK`, ou "
            "`MISSING` : aucun administrateur principal actif, administration à régulariser, organisation non "
            "publique, aucune promotion automatique) et `under_review` (création en cours d'examen)."
        ),
    )
    def get(self, request, pk):
        organization, role = get_organization_for_member(request.user, pk)
        return _private(Response(serialize_internal(request, organization, role)))


def serialize_restriction(restriction, effective_measures, now):
    """`Restriction` du contrat L1-17 §2.1 : LISTE BLANCHE stricte (règle 10). Jamais `internal_note`, `imposed_by`,
    `lifted_by`, `source_type`, `source_id`, `lift_reason`. Divulgation limitée : `communicated_reason` nul (catégorie,
    explication, action requise et recours restent servis). L'action requise est toujours RÉALISABLE : une action devenue
    impossible par une mesure posée après coup est présentée comme `CONTACT_SUPPORT` (C1)."""
    action = restriction.required_action
    if not is_action_realizable(action, effective_measures | {restriction.measure}):
        action = FALLBACK_REQUIRED_ACTION
    limited = restriction.disclosure == restriction.DISCLOSURE_LIMITED
    category = restriction.category
    return {
        'id': str(restriction.pk),
        'status': presented_status(restriction, now),
        'measure': restriction.measure,
        'scope': {'type': restriction.scope_type, 'id': str(restriction.scope_id) if restriction.scope_id else None},
        'category': {'code': category.code, 'label': category.label},
        'explanation': category.explanation,
        'communicated_reason': None if limited else (restriction.communicated_reason or None),
        'disclosure': restriction.disclosure,
        'since': _iso(restriction.starts_at),
        'ends_at': _iso(restriction.ends_at),
        'required_action': {'code': action, 'detail': (restriction.required_action_detail or None)
                            if action == restriction.required_action else None},
        'appeal': {'mode': restriction.appeal_mode, 'deadline': _iso(restriction.appeal_deadline)},
        'lifted_at': _iso(restriction.lifted_at),
    }


RESTRICTION_SCHEMA = inline_serializer('OrganizationRestriction', {
    'id': serializers.UUIDField(),
    'status': serializers.ChoiceField(choices=('ACTIVE', 'LIFTED', 'EXPIRED')),
    'measure': serializers.ChoiceField(choices=capabilities.MEASURES),
    'scope': inline_serializer('RestrictionScope', {
        'type': serializers.ChoiceField(choices=capabilities.SCOPE_TYPES), 'id': serializers.UUIDField(allow_null=True),
    }),
    'category': inline_serializer('RestrictionCategoryRef', {
        'code': serializers.CharField(), 'label': serializers.CharField(),
    }),
    'explanation': serializers.CharField(),
    'communicated_reason': serializers.CharField(allow_null=True),
    'disclosure': serializers.ChoiceField(choices=('STANDARD', 'LIMITED')),
    'since': serializers.DateTimeField(),
    'ends_at': serializers.DateTimeField(allow_null=True),
    'required_action': inline_serializer('RestrictionRequiredAction', {
        'code': serializers.CharField(), 'detail': serializers.CharField(allow_null=True),
    }),
    'appeal': inline_serializer('RestrictionAppeal', {
        'mode': serializers.CharField(), 'deadline': serializers.DateTimeField(allow_null=True),
    }),
    'lifted_at': serializers.DateTimeField(allow_null=True),
})
RESTRICTION_PAGE_SCHEMA = inline_serializer('OrganizationRestrictionPage', {
    'count': serializers.IntegerField(),
    'next': serializers.URLField(allow_null=True),
    'previous': serializers.URLField(allow_null=True),
    'results': RESTRICTION_SCHEMA,
})


class OrganizationRestrictionsView(APIView):
    """`GET organizations/<uuid>/restrictions/` : détail des restrictions pour les administrateurs de l'organisation
    (`org.view_restrictions`, contrat L1-17 §2.1). Non-membre ou organisation inexistante : `DENY_RELATION` ; autre rôle :
    `DENY_PERMISSION` ; compte restreint : `DENY_SECURITY` ; permise sous suspension, fermeture et archivage."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    @extend_schema(
        operation_id='organizations_restrictions_list', responses=RESTRICTION_PAGE_SCHEMA,
        parameters=[
            OpenApiParameter('history', bool, required=False),
            OpenApiParameter('page', int, required=False), OpenApiParameter('page_size', int, required=False),
        ],
        description=(
            "Restrictions en vigueur (ou, avec `history=true`, aussi levées et échues), effectives d'abord. Jamais de "
            "note interne, d'auteur ni d'origine. Divulgation limitée : `communicated_reason` nul. Autre valeur de "
            "`history` : 400 `invalid_filter`."
        ),
    )
    def get(self, request, pk):
        listing = list_restrictions_for_members(request.user, pk, history=request.query_params.get('history'))
        paginator = StandardPagination()
        page = paginator.paginate_queryset(listing.queryset, request, view=self)
        results = [serialize_restriction(item, listing.measures, listing.now) for item in page]
        return _private(paginator.get_paginated_response(results))


CLOSURE_REQUEST_SCHEMA = inline_serializer('OrganizationClosureRequest', {
    'confirm': serializers.BooleanField(),
    'password': serializers.CharField(write_only=True),
    'reason_code': serializers.ChoiceField(choices=CLOSURE_REASONS),
})
CLOSURE_SCHEMA = inline_serializer('OrganizationClosure', {
    'organization_id': serializers.UUIDField(),
    'lifecycle_status': serializers.ChoiceField(choices=[
        capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT, capabilities.LIFECYCLE_CLOSING,
        capabilities.LIFECYCLE_ARCHIVED,
    ]),
    'closure_effective_at': serializers.DateTimeField(allow_null=True),
    'pending_obligations': serializers.ListField(child=serializers.CharField()),
})
CONFIRM_SCHEMA = inline_serializer('OrganizationConfirm', {'confirm': serializers.BooleanField()})


def _serialize_closure(outcome):
    organization = outcome.organization
    return {
        'organization_id': str(organization.pk), 'lifecycle_status': organization.lifecycle_status,
        'closure_effective_at': _iso(
            organization.closure_effective_at if organization.lifecycle_status == capabilities.LIFECYCLE_CLOSING else None,
        ),
        'pending_obligations': list(outcome.pending_obligations),
    }


@method_decorator(sensitive_post_parameters('password'), name='dispatch')
class OrganizationClosureView(APIView):
    """`POST organizations/<uuid>/closure/` : demande de fermeture (`org.archive`, administrateur principal effectif, mot
    de passe ressaisi, motif codé) ; `DELETE` : annulation tant que la fermeture n'est pas effective (contrat L1-17 §3.1 et
    §3.2). Remplace `POST archive/`, supprimée."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['post', 'delete', 'options']

    def get_throttles(self):
        # `org_sensitive` pour la demande (ressaisie du mot de passe), `org_write` pour l'annulation (contrat §9).
        throttle = OrganizationSensitiveThrottle if self.request is not None and self.request.method == 'POST'             else OrganizationWriteThrottle
        return [throttle()]

    @extend_schema(
        operation_id='organizations_closure_request', request=CLOSURE_REQUEST_SCHEMA, responses=CLOSURE_SCHEMA,
        description=(
            "Demande la fermeture de l'organisation. Délai `closure_delay_days` (voir `organizations/limits/`) : 0 = "
            "archivage immédiat si aucune obligation n'est ouverte. `pending_obligations` : codes seulement. 400 "
            "`confirm` ou `reason_code` ; 403 `reauthentication_failed` ; 409 `closure_already_requested`."
        ),
    )
    def post(self, request, pk):
        data = _body(request)
        outcome = request_closure(
            request.user, pk, data.get('reason_code'), data.get('confirm') is True, data.get('password'),
        )
        return _private(Response(_serialize_closure(outcome)))

    @extend_schema(
        operation_id='organizations_closure_cancel', request=None, responses=CLOSURE_SCHEMA,
        description="Annule la fermeture en cours. 409 `closure_not_pending` ; 403 `DENY_OBJECT_STATE` si archivée.",
    )
    def delete(self, request, pk):
        return _private(Response(_serialize_closure(cancel_closure(request.user, pk))))


class OrganizationResumeView(APIView):
    """`POST organizations/<uuid>/resume/` : confirme l'activité d'une organisation dormante (`org.confirm_activity`,
    contrat L1-17 §3.3). Renvoie `OrganizationInternal`."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OrganizationWriteThrottle]
    http_method_names = ['post', 'options']

    @extend_schema(
        operation_id='organizations_resume', request=CONFIRM_SCHEMA, responses=None,
        description="`confirm` vrai obligatoire (400 sinon). 409 `organization_not_dormant`.",
    )
    def post(self, request, pk):
        if _body(request).get('confirm') is not True:
            raise serializers.ValidationError({'confirm': ["Confirmez que l'organisation est toujours en activité."]})
        organization = resume_organization(request.user, pk)
        return _private(Response(serialize_internal(
            request, organization, get_active_role(request.user.pk, organization.pk),
        )))


class OrganizationLeaveView(APIView):
    """`POST organizations/<uuid>/leave/` : sortie volontaire (tout membre actif). Permise aussi sur une
    organisation suspendue ou archivée ; refusée au dernier administrateur principal (409 `last_owner`)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OrganizationWriteThrottle]

    def post(self, request, pk):
        leave_organization(request.user, pk)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


# --- Équipe (ADR 0008, contrat L1-01 §1) ----------------------------------------------------------------------

# Composants OpenAPI définis UNE fois (une seule classe par nom de composant : aucune collision `Member`/`Scope`).
@extend_schema_serializer(component_name='Scope')
class ScopeSchemaSerializer(serializers.Serializer):
    """Objet `Scope` (contrat §7.1, clés exactes) : V1, seule valeur `{"type": "ORGANIZATION", "id": null}`."""

    type = serializers.ChoiceField(choices=capabilities.SCOPE_TYPES)
    id = serializers.UUIDField(allow_null=True)


@extend_schema_serializer(component_name='Member')
class MemberSchemaSerializer(serializers.Serializer):
    """Objet `Member` (contrat §0 et §7.1, clés exactes)."""

    membership_id = serializers.UUIDField()
    display_name = serializers.CharField()
    role = serializers.ChoiceField(choices=capabilities.ROLES)
    joined_at = serializers.DateTimeField()
    is_self = serializers.BooleanField()
    is_last_effective_owner = serializers.BooleanField(allow_null=True)
    scope = ScopeSchemaSerializer()


def _member_schema(**kwargs):
    return MemberSchemaSerializer(**kwargs)


MEMBER_SCHEMA = _member_schema()
MEMBER_PAGE_SCHEMA = inline_serializer('MemberPage', {
    'count': serializers.IntegerField(),
    'next': serializers.URLField(allow_null=True),
    'previous': serializers.URLField(allow_null=True),
    'results': _member_schema(many=True),
})
ROLE_CHANGE_SCHEMA = inline_serializer('MemberRoleChange', {
    'role': serializers.ChoiceField(choices=capabilities.ROLES),
    'scope': ScopeSchemaSerializer(required=False, allow_null=True),
    'confirm': serializers.BooleanField(required=False),
    'password': serializers.CharField(required=False, write_only=True),
})


def serialize_scope(holder):
    """`Scope` d'une appartenance ou d'une invitation (contrat §7.1)."""
    return {'type': holder.scope_type, 'id': str(holder.scope_id) if holder.scope_id else None}


def serialize_member(membership, actor, can_manage, sole_owner_id):
    """`Member` (contrat §0 et §7.1, clés exactes). Jamais de téléphone, e-mail, nom complet, photo ni identifiant de
    compte. `is_last_effective_owner` n'est révélé qu'aux appelants `org.manage_members` (sinon `null`)."""
    return {
        'membership_id': str(membership.pk),
        'display_name': public_display_name(membership.user.full_name),
        'role': membership.role,
        'joined_at': _iso(membership.joined_at),
        'is_self': membership.user_id == actor.pk,
        'is_last_effective_owner': (membership.user_id == sole_owner_id) if can_manage else None,
        'scope': serialize_scope(membership),
    }


def _body(request):
    data = request.data
    if not hasattr(data, 'get'):
        raise serializers.ValidationError({'non_field_errors': ["Corps de requête invalide."]})
    return data


class OrganizationMembersView(APIView):
    """`GET organizations/<uuid>/members/` : membres actifs, paginé (`org.view_internal`, tout rôle).
    `POST` n'existe pas (405) : l'ajout direct est remplacé par les invitations (ADR 0008)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    @extend_schema(
        operation_id='organizations_members_list', responses=MEMBER_PAGE_SCHEMA,
        parameters=[OpenApiParameter('page', int, required=False), OpenApiParameter('page_size', int, required=False)],
    )
    def get(self, request, pk):
        team = list_members(request.user, pk)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(team.queryset, request, view=self)
        results = [
            serialize_member(member, request.user, team.can_manage, team.sole_effective_owner_id) for member in page
        ]
        return _private(paginator.get_paginated_response(results))


@method_decorator(sensitive_post_parameters('password'), name='dispatch')
class OrganizationMemberDetailView(APIView):
    """`PATCH` (rôle) et `DELETE` (retrait) d'un membre, par `membership_id`. Le mot de passe n'est exigé que pour
    la rétrogradation d'un administrateur principal (ADR 0010 §9.2) ; `role=OWNER` est refusé (nomination)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OrganizationWriteThrottle, OrganizationSensitiveThrottle]
    http_method_names = ['patch', 'delete', 'options']

    @extend_schema(
        operation_id='organizations_members_change_role', request=ROLE_CHANGE_SCHEMA, responses=MEMBER_SCHEMA,
        description=(
            "Change le rôle d'un membre (contrat L1-01 §7.2). `role=OWNER` : 400 `use_primary_admin_nomination` "
            "(nommer un administrateur principal passe par `primary-admin-nominations/`). Rétrogradation d'un "
            "administrateur principal : `confirm` et `password` ; celle d'un autre administrateur principal d'une "
            "organisation à vérification renforcée : 409 `primary_admin_change_requires_verification`."
        ),
    )
    def patch(self, request, pk, membership_id):
        data = _body(request)
        membership = change_role(
            request.user, pk, membership_id, data.get('role'),
            confirm=data.get('confirm') is True, password=data.get('password'), scope=data.get('scope'),
        )
        sole = sole_effective_owner_id(pk)
        return _private(Response(serialize_member(membership, request.user, True, sole)))

    @extend_schema(operation_id='organizations_members_remove', request=None, responses={204: None})
    def delete(self, request, pk, membership_id):
        remove_member(request.user, pk, membership_id)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


# --- Changement de nom (L1-20-B5, contrat L1-17 §4) ---------------------------------------------------------------

NAME_CHANGE_REQUEST_SCHEMA = inline_serializer('OrganizationNameChangeBody', {
    'change_type': serializers.CharField(),
    'proposed_display_name': serializers.CharField(required=False, allow_blank=True),
    'proposed_legal_name': serializers.CharField(required=False, allow_blank=True),
    'reason_code': serializers.CharField(),
    'note': serializers.CharField(required=False, allow_blank=True),
    'confirm': serializers.BooleanField(),
    'password': serializers.CharField(write_only=True),
})
NAME_CHANGE_SCHEMA = inline_serializer('NameChangeRequest', {
    'id': serializers.UUIDField(), 'status': serializers.CharField(), 'change_type': serializers.CharField(),
    'current_display_name': serializers.CharField(), 'current_legal_name': serializers.CharField(),
    'proposed_display_name': serializers.CharField(), 'proposed_legal_name': serializers.CharField(),
    'reason_code': serializers.CharField(), 'note': serializers.CharField(),
    'documents': inline_serializer('NameChangeDocument', {
        'id': serializers.UUIDField(), 'document_type': serializers.CharField(), 'status': serializers.CharField(),
    }, many=True),
    'requested_at': serializers.DateTimeField(), 'decided_at': serializers.DateTimeField(allow_null=True),
    'decision_reason': serializers.CharField(allow_null=True), 'is_mine': serializers.BooleanField(),
})


def serialize_name_change(request, actor):
    """`NameChangeRequest` (contrat L1-17 §4.2) : jamais l'identité du demandeur (seulement `is_mine`) ni du réviseur, ni
    une URL de fichier. Les pièces sont lues dans le préchargement de la demande."""
    documents = sorted(request.documents.all(), key=lambda document: (document.created_at, str(document.pk)))
    return {
        'id': str(request.pk), 'status': request.status, 'change_type': request.change_type,
        'current_display_name': request.current_display_name, 'current_legal_name': request.current_legal_name,
        'proposed_display_name': request.proposed_display_name, 'proposed_legal_name': request.proposed_legal_name,
        'reason_code': request.reason_code, 'note': request.requester_note,
        'documents': [
            {'id': str(document.pk), 'document_type': document.document_type, 'status': document.status}
            for document in documents
        ],
        'requested_at': _iso(request.created_at), 'decided_at': _iso(request.decided_at),
        'decision_reason': request.decision_reason or None, 'is_mine': request.requested_by_id == actor.pk,
    }


@method_decorator(sensitive_post_parameters('password'), name='dispatch')
class OrganizationNameChangeRequestsView(APIView):
    """`GET`/`POST organizations/<uuid>/name-change-requests/` : liste et dépôt d'une demande de changement de nom
    (`org.request_name_change`, Administrateur principal et Administrateur ; mot de passe ressaisi à la création)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'post', 'head', 'options']

    def get_throttles(self):
        if self.request is not None and self.request.method == 'POST':
            return [OrganizationSensitiveThrottle()]
        return []

    @extend_schema(
        operation_id='organizations_name_change_requests_list', responses=None,
        parameters=[OpenApiParameter('page', int, required=False), OpenApiParameter('page_size', int, required=False)],
        description="Demandes de changement de nom, plus récentes d'abord (paginé).",
    )
    def get(self, request, pk):
        queryset = list_name_change_requests(request.user, pk)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return _private(paginator.get_paginated_response([serialize_name_change(item, request.user) for item in page]))

    @extend_schema(
        operation_id='organizations_name_change_requests_create', request=NAME_CHANGE_REQUEST_SCHEMA,
        responses={201: NAME_CHANGE_SCHEMA},
        description=(
            "Dépose une demande de changement de nom. 400 : `change_type`, `reason_code`, `invalid_name`, "
            "`nothing_to_change`, `confirm` ; 403 `reauthentication_failed` ; 409 `name_change_not_required` (utiliser "
            "`PATCH`), `name_change_already_open`."
        ),
    )
    def post(self, request, pk):
        data = _body(request)
        created = create_name_change_request(
            request.user, pk, data.get('change_type'), data.get('proposed_display_name'),
            data.get('proposed_legal_name'), data.get('reason_code'), data.get('note'), data.get('confirm') is True,
            data.get('password'),
        )
        return _private(Response(serialize_name_change(created, request.user), status=status.HTTP_201_CREATED))


class OrganizationNameChangeCancelView(APIView):
    """`POST organizations/<uuid>/name-change-requests/<uuid>/cancel/` : annulation par le demandeur ou l'Administrateur
    principal effectif."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [OrganizationWriteThrottle]
    http_method_names = ['post', 'options']

    @extend_schema(
        operation_id='organizations_name_change_requests_cancel', request=None, responses=NAME_CHANGE_SCHEMA,
        description="403 `DENY_PERMISSION` (ni demandeur ni administrateur principal) ; 404 ; 409 `name_change_not_open`.",
    )
    def post(self, request, pk, request_id):
        cancelled = cancel_name_change_request(request.user, pk, request_id)
        return _private(Response(serialize_name_change(cancelled, request.user)))

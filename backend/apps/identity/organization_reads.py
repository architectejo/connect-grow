"""Lectures des organisations : état de vérification dérivé, liste publique, limites (ADR 0006, 9.2 et 17.2).

Aucune écriture. Les « claims » et la synthèse sont dérivés par `identity.verification` (T4, source unique,
règle 3 / A6) ; ce module ne fait que les présenter dans les formes documentées (ADR 9.2). Seuls les filtres
`claim` et `fully_verified` de la liste publique sont exprimés en sous-requêtes ORM (pagination côté base) ; un
test vérifie qu'ils restent cohérents avec `verification.get_verification_summaries`.

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
from collections import defaultdict

from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Lower
from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail

from apps.moderation import services as moderation_services

from . import capabilities, organizations, verification
from .models import (
    KycDocument, Membership, Organization, OrganizationCategory, OrganizationDocumentRequirement,
    OrganizationNameChangeRequest,
)

SEARCH_MAX_LENGTH = 100
STATE_NONE = 'NONE'
STATE_MISSING_T4 = verification.STATUS_MISSING


def get_verification_data(organizations_list) -> dict:
    """Claims et synthèse par lot, pour la liste publique : `{organization_id: {'verified_claims': [...],
    'summary': {...}}}`. Dérivation unique de `identity.verification` (T4) : rien n'est recalculé ici."""
    return verification.get_verification_summaries([o.pk for o in organizations_list])


def get_internal_verification(organization) -> dict:
    """Bloc `verification` de `OrganizationInternal` (ADR 9.2) : `required[{document_type,label,state}]`,
    `verified_claims`, `summary`. Construit depuis `verification.get_verification_state` (T4).
    `state` : `VALIDE` si le type est prouvé (présent dans les claims), sinon le statut de la pièce la plus
    récente (`EN_ATTENTE`, `REFUSE`), `NONE` si aucune pièce n'a été déposée (MANQUANTE côté T4)."""
    data = verification.get_verification_state(organization)
    proven = {c['code'] for c in data['verified_claims']}
    required = []
    for item in data['requirements']:
        if item['claim_code'] in proven:
            state = KycDocument.STATUS_VALIDE
        elif item['status'] == STATE_MISSING_T4:
            state = STATE_NONE
        else:
            state = item['status']
        required.append({
            'document_type': item['document_type'], 'label': item['document_type_label'], 'state': state,
        })
    return {'required': required, 'verified_claims': data['verified_claims'], 'summary': data['summary']}


def get_category_ids_by_organization(organizations_list) -> dict:
    """UUID de catégories triés, par organisation (une requête)."""
    return get_category_ids_by_organization_ids(o.pk for o in organizations_list)


def get_category_ids_by_organization_ids(organization_ids) -> dict:
    """Idem à partir des identifiants, pour les autres domaines (qui n'ont pas les modèles)."""
    ids = list(organization_ids)
    result = defaultdict(list)
    for organization_id, category_id in OrganizationCategory.objects.filter(
        organization_id__in=ids,
    ).values_list('organization_id', 'category_id'):
        result[organization_id].append(category_id)
    return {key: sorted(values, key=str) for key, values in result.items()}


def governance_block(under_review, primary_admin_state) -> dict:
    """Clé `governance` de `OrganizationInternal` et des éléments ORGANIZATION de `contexts/` (contrat §7.6). Réservée
    aux membres, tous rôles : jamais `assurance_level`, jamais de seuil ni de cause (revue, administration manquante)."""
    return {'primary_admin_state': primary_admin_state, 'under_review': bool(under_review)}


def get_organization_governance(organization) -> dict:
    return governance_block(
        organization.creation_review_status == Organization.CREATION_REVIEW_PENDING, organization.primary_admin_state,
    )


def is_name_locked(organization) -> bool:
    """Vrai si `PATCH name` ou `legal_name` renverrait `409 name_locked_by_verification` : une pièce de vérification de
    l'organisation est validée ou en cours d'examen, ou une demande de changement de nom est ouverte (contrat L1-17 §1.1,
    §4.1). Les pièces rattachées à une demande de nom ne comptent pas. Deux requêtes au plus."""
    return organizations.name_is_locked(organization)


def get_open_name_change_id(organization):
    """Identifiant de la demande de changement de nom ouverte, sinon `None` (contrat L1-17 §1.1, `name_change`)."""
    return OrganizationNameChangeRequest.objects.filter(
        organization=organization, status__in=OrganizationNameChangeRequest.OPEN_STATUSES,
    ).values_list('pk', flat=True).first()


def get_organization_limits() -> dict:
    """Limites informatives pour le front (il ne code aucune limite). Rien de propre à l'utilisateur ;
    le serveur valide toujours. Aucun seuil anti-abus n'y figure (plafond technique, revue de création : ADR 0010 D8,
    Q22) : un seuil de sécurité ne se publie pas."""
    settings_row = organizations.get_identity_settings()
    return {
        'max_categories_per_context': settings_row.max_categories_per_context,
        'name_min_length': organizations.NAME_MIN_LENGTH,
        'name_max_length': organizations.NAME_MAX_LENGTH,
        'description_max_length': organizations.DESCRIPTION_MAX_LENGTH,
        'invitation_ttl_days': settings_row.invitation_ttl_days,
        'max_pending_invitations': settings_row.max_pending_invitations,
        # Délai affiché avant la demande de fermeture (contrat L1-17 §3.1, C3) : 0 = immédiate sans obligation ouverte.
        'closure_delay_days': settings_row.closure_delay_days,
    }


def _validated_exists(document_type=None):
    """Sous-requête : l'organisation externe a une pièce VALIDE (du type donné, sinon du type exigé de la
    ligne d'exigence courante)."""
    documents = KycDocument.objects.filter(
        KycDocument.counting_q(), verification.valid_now_q(), organization_id=OuterRef('pk'), status=KycDocument.STATUS_VALIDE,
    )
    if document_type is not None:
        documents = documents.filter(document_type=document_type)
    return Exists(documents)


def public_organization_ids_queryset():
    """Sous-requête `values('id')` des organisations publiques, MÊME règle que
    `sellers.get_seller_context_public_flags` (cycle de vie opérationnel ACTIVE ou DORMANT, sans masquage, hors revue
    de création, administration régularisée, au moins un propriétaire effectif). À utiliser en `__in=` : aucune liste
    d'identifiants n'est relue ni renvoyée à la base (ADR 0006, A7)."""
    led = Membership.objects.filter(
        organization_id=OuterRef('pk'), role=capabilities.ROLE_OWNER, status=Membership.STATUS_ACTIVE,
        user__is_active=True,
    ).filter(~Exists(moderation_services.blocking_sanctions_for(OuterRef('user_id'))))
    return Organization.objects.filter(
        lifecycle_status__in=capabilities.OPERATIONAL_LIFECYCLES, public_visibility_blocked=False,
    ).exclude(
        creation_review_status=Organization.CREATION_REVIEW_PENDING,
    ).exclude(primary_admin_state=Organization.PRIMARY_ADMIN_MISSING).filter(Exists(led)).order_by().values('id')


def public_organizations_queryset(params):
    """Organisations ACTIVE et publiques, filtrées par `search` (nom et description), `org_type`, `claim` et
    `fully_verified` ; tri par nom (casse ignorée) puis identifiant. Toute valeur de filtre invalide est
    refusée (400) plutôt qu'ignorée : un filtre perdu afficherait des organisations non vérifiées sous
    une étiquette « vérifiée »."""
    # Même règle que `is_seller_context_public` (A7) : au moins un propriétaire actif, compte actif et sans sanction
    # bloquante ; sinon l'organisation n'est pas listée (ses offres sont masquées et sa fiche répond 404). Une
    # organisation retenue en revue de création ou à l'administration à régulariser n'est pas listée non plus
    # (ADR 0010 D8, D9).
    led = Membership.objects.filter(
        organization_id=OuterRef('pk'), role=capabilities.ROLE_OWNER, status=Membership.STATUS_ACTIVE,
        user__is_active=True,
    ).filter(~Exists(moderation_services.blocking_sanctions_for(OuterRef('user_id'))))
    # Annuaire : seules les organisations ACTIVE (une dormante en sort, ADR 0011 D8) dont la visibilité publique n'est
    # masquée ni par une suspension totale ni par une mesure de masquage.
    queryset = Organization.objects.filter(
        lifecycle_status=capabilities.LIFECYCLE_ACTIVE, public_visibility_blocked=False,
    ).exclude(
        creation_review_status=Organization.CREATION_REVIEW_PENDING,
    ).exclude(primary_admin_state=Organization.PRIMARY_ADMIN_MISSING).filter(Exists(led))

    search = params.get('search')
    if search and len(search.strip()) > SEARCH_MAX_LENGTH:
        raise serializers.ValidationError({'search': [ErrorDetail(
            f"La recherche ne doit pas dépasser {SEARCH_MAX_LENGTH} caractères.", 'search_too_long',
        )]})
    if search and search.strip():
        queryset = queryset.filter(Q(name__icontains=search.strip()) | Q(description__icontains=search.strip()))

    org_type = params.get('org_type')
    if org_type:
        if org_type not in dict(Organization._meta.get_field('org_type').choices):
            raise serializers.ValidationError({'org_type': [ErrorDetail("Type d'organisation inconnu.", 'invalid_org_type')]})
        queryset = queryset.filter(org_type=org_type)

    claim = params.get('claim')
    if claim:
        document_type = _document_for_claim(claim)
        if document_type is None:
            raise serializers.ValidationError({'claim': [ErrorDetail("Claim inconnu.", 'invalid_claim')]})
        # Pièce validée ET exigée pour ce type d'organisation (cohérent avec les claims affichés).
        required = OrganizationDocumentRequirement.objects.filter(
            org_type=OuterRef('org_type'), document_type=document_type,
        )
        queryset = queryset.filter(Exists(required), _validated_exists(document_type))

    fully_verified = params.get('fully_verified')
    if fully_verified is not None:
        value = fully_verified.strip().lower()
        if value not in ('true', 'false'):
            raise serializers.ValidationError({'fully_verified': [
                ErrorDetail("Valeur attendue : true ou false.", 'invalid_filter'),
            ]})
        has_requirements = Exists(OrganizationDocumentRequirement.objects.filter(org_type=OuterRef('org_type')))
        queryset = queryset.annotate(has_requirements=has_requirements, has_missing=_missing_requirement())
        if value == 'true':
            queryset = queryset.filter(has_requirements=True, has_missing=False)
        else:
            queryset = queryset.exclude(has_requirements=True, has_missing=False)

    return queryset.order_by(Lower('name'), 'id')


def _missing_requirement():
    """Sous-requête : au moins une pièce exigée du type de l'organisation n'est pas validée."""
    validated = KycDocument.objects.filter(
        KycDocument.counting_q(), verification.valid_now_q(), organization_id=OuterRef(OuterRef('pk')), status=KycDocument.STATUS_VALIDE,
        document_type=OuterRef('document_type'),
    )
    return Exists(
        OrganizationDocumentRequirement.objects.filter(org_type=OuterRef('org_type')).filter(~Exists(validated))
    )


def _document_for_claim(code):
    """Type de pièce correspondant à un code de claim (table de présentation de `identity.verification`)."""
    for document_type, (claim_code, _, _scope) in verification.CLAIMS.items():
        if claim_code == code:
            return document_type
    return None

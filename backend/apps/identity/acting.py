"""Contexte actif : résolution de l'en-tête `X-Context`, autorisation par capacité, liste des contextes
(ADR 0006, section 6 ; décision D3).

Principes :
- l'en-tête est revalidé en base à CHAQUE requête qui en a besoin ; aucun cache de rôle ni d'appartenance
  (ni `lru_cache`, ni cache Django, ni claim JWT) : une révocation est effective à la requête suivante.
  Le résultat n'est mémorisé que sur l'objet `request`, pour la durée de la requête ;
- en-tête absent = contexte personnel ; présent mais vide, mal formé ou de type inconnu = refus
  `DENY_CONTEXT`, jamais de repli silencieux ;
- pas d'oracle d'existence : une organisation inexistante et une organisation dont on n'est pas membre
  produisent exactement la même réponse (`DENY_RELATION`) ;
- `is_staff` et `is_superuser` ne contournent rien ; aucun plan ni droit commercial n'entre ici (règle 2).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
import uuid
from dataclasses import dataclass
from typing import Optional

from django.db.models.functions import Lower
from rest_framework import permissions

from apps.moderation.services import is_user_restricted

from apps.common.contexts import (
    CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER, DENY_CONTEXT, DENY_OBJECT_STATE, DENY_PERMISSION,
    DENY_RELATION, DENY_SECURITY, ActingContext, ContextDenied,
)

from django.db.models import Q

from . import capabilities, lifecycle
from .models import Membership, Organization, ProviderProfile, User

CONTEXT_HEADER = 'X-Context'
CONTEXT_HEADER_META_KEY = 'HTTP_X_CONTEXT'
_REQUEST_CACHE_ATTR = '_acting_context'

_VALID_TYPES = (CONTEXT_USER, CONTEXT_PROVIDER, CONTEXT_ORGANIZATION)

# Messages uniformes : jamais de nom d'organisation ni d'information sur d'autres membres.
MSG_MALFORMED = "Le contexte demandé est invalide."
MSG_NOT_MEMBER = "Vous n'agissez pas pour ce contexte."
MSG_SUSPENDED = lifecycle.MSG_SUSPENDED
MSG_ARCHIVED = lifecycle.MSG_ARCHIVED
MSG_PROVIDER_ARCHIVED = "Ce profil de prestataire est archivé."
MSG_FORBIDDEN = "Votre rôle ne permet pas cette action dans ce contexte."
MSG_ACCOUNT_UNUSABLE = "Votre compte ne permet pas cette action."

# Seule capacité encore permise à un compte désactivé ou restreint : la sortie volontaire.
_CAPABILITY_ALLOWED_WHEN_RESTRICTED = 'org.leave'


def _parse_header(raw):
    """(type, id) ou lève `DENY_CONTEXT`. `USER` seul désigne le compte (id = None). L'UUID doit être au
    format canonique minuscule : pas de normalisation permissive (casse, accolades, espaces)."""
    if not isinstance(raw, str):
        raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
    if raw == CONTEXT_USER:
        return CONTEXT_USER, None
    context_type, sep, raw_id = raw.partition(':')
    if not sep or context_type not in _VALID_TYPES:
        raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
    try:
        parsed = uuid.UUID(raw_id)
    except (ValueError, AttributeError, TypeError):
        raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
    if str(parsed) != raw_id:
        raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
    return context_type, parsed


def _provider_state(user_id, provider_id):
    """Statut du profil prestataire si c'est bien celui de `user_id`, sinon None (même résultat pour
    un profil inexistant et pour celui d'un autre compte). Une requête."""
    row = ProviderProfile.objects.filter(pk=provider_id).values_list('user_id', 'status').first()
    if row is None or row[0] != user_id:
        return None
    return row[1]


# Un contexte `X-Context` ne se résout que pour une organisation opérationnelle : la capacité n'est pas encore connue
# au moment de la résolution, on applique donc la garde avec une capacité ordinaire (aucune des capacités permises
# sous suspension, fermeture ou archivage). Les organisations indisponibles ne sont jamais des contextes activables
# (contrat L1-17 §1.2) ; leurs capacités permises passent par `authorize_on`, par objet.
_CONTEXT_PROBE_CAPABILITY = 'offer.publish'


def _membership_state(user_id, organization_id):
    """(rôle, cycle de vie, résumé des mesures, type de périmètre, identifiant de périmètre) pour une appartenance
    ACTIVE, sinon None. Une requête (jointure)."""
    return Membership.objects.filter(
        user_id=user_id, organization_id=organization_id, status=Membership.STATUS_ACTIVE,
    ).values_list(
        'role', 'organization__lifecycle_status', 'organization__active_restriction_measures', 'scope_type', 'scope_id',
    ).first()


def _check_organization_state(lifecycle_status, measures, capability=None):
    """Garde d'état de l'organisation (`capabilities.organization_gate`, contrôles 2 et 3 de l'ordre) ; sans capacité
    connue, la garde stricte du contexte (voir `_CONTEXT_PROBE_CAPABILITY`)."""
    denial = lifecycle.gate_denial(capability or _CONTEXT_PROBE_CAPABILITY, lifecycle_status, measures)
    if denial is not None:
        raise denial


def _ensure_actor_usable(user, capability=None):
    """Garde unique de l'état du COMPTE (même logique que `organizations._authorize_member`) : `is_active`
    relu en base (jamais l'attribut d'un objet possiblement périmé ou factice) et absence de sanction
    bloquante, sinon `DENY_SECURITY`. Seule la sortie volontaire (`org.leave`) reste permise. Ne dépend que
    de l'acteur : n'apprend rien sur l'existence d'un contexte. Deux requêtes SQL."""
    if capability == _CAPABILITY_ALLOWED_WHEN_RESTRICTED:
        return
    if not User.objects.filter(pk=user.pk, is_active=True).exists() or is_user_restricted(user.pk):
        raise ContextDenied(DENY_SECURITY, MSG_ACCOUNT_UNUSABLE)


def resolve_acting_context(user, raw_header=None, allow_restricted=False) -> ActingContext:
    """Contexte sous lequel `user` agit. `raw_header` : valeur brute de `X-Context`, ou None si l'en-tête
    est absent (contexte personnel). Un compte désactivé ou restreint est refusé (`DENY_SECURITY`) pour tout
    contexte. Coût : 2 requêtes pour la garde du compte + au plus 1 pour le contexte (ADR 0006, 6.2).
    `allow_restricted` : saute la garde du compte, réservé aux gestes de retrait (retirer un consentement)."""
    if not allow_restricted:
        _ensure_actor_usable(user)
    if raw_header is None:
        return ActingContext(user.pk, CONTEXT_USER, user.pk)
    context_type, context_id = _parse_header(raw_header)

    if context_type == CONTEXT_USER:
        if context_id is not None and context_id != user.pk:
            raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
        return ActingContext(user.pk, CONTEXT_USER, user.pk)

    if context_type == CONTEXT_PROVIDER:
        provider_status = _provider_state(user.pk, context_id)
        if provider_status is None:
            raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
        if provider_status != ProviderProfile.STATUS_ACTIVE:
            raise ContextDenied(DENY_OBJECT_STATE, MSG_PROVIDER_ARCHIVED)
        return ActingContext(user.pk, CONTEXT_PROVIDER, context_id)

    state = _membership_state(user.pk, context_id)
    if state is None:
        raise ContextDenied(DENY_RELATION, MSG_NOT_MEMBER)
    role, lifecycle_status, measures, scope_type, scope_id = state
    _check_organization_state(lifecycle_status, measures)
    return ActingContext(
        user.pk, CONTEXT_ORGANIZATION, context_id, role, scope_type=scope_type, scope_id=scope_id,
        restriction_measures=tuple(sorted(capabilities.parse_measures(measures))),
    )


def get_acting_context(request, allow_restricted=False) -> ActingContext:
    """Contexte actif de la requête DRF, résolu une seule fois (mémorisation sur `request` seulement).
    Lève `ContextDenied`. Utilisateur non authentifié : `DENY_CONTEXT` (les vues exigent aussi
    `IsAuthenticated`, ce qui donne le 401 natif avant d'arriver ici)."""
    cached = getattr(request, _REQUEST_CACHE_ATTR, None)
    if cached is not None:
        return cached
    user = request.user
    if user is None or not user.is_authenticated:
        raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
    raw = request._request.META.get(CONTEXT_HEADER_META_KEY)
    ctx = resolve_acting_context(user, raw, allow_restricted=allow_restricted)
    setattr(request, _REQUEST_CACHE_ATTR, ctx)
    return ctx


def authorize(ctx: ActingContext, capability, target_scope=None, ignore_restrictions=False) -> ActingContext:
    """Refus `DENY_PERMISSION` si le rôle du contexte n'a pas la capacité, puis, pour une organisation, si le
    périmètre de l'appartenance ne couvre pas `target_scope` (`capabilities.scope_allows` ; `None` = organisation
    entière : un périmètre `CITY` ou `UNIT` est refusé par défaut, sauf `org.leave`), puis, en dernier (contrôle 6),
    `DENY_RESTRICTION` (avec `measure`) si une restriction ciblée en vigueur retire la capacité. Capacité inconnue :
    erreur de programmation (`UnknownCapability`), pas un refus.

    `ignore_restrictions` : réservé aux gestes qui RÉDUISENT l'exposition (mise en pause d'une offre : ADR 0011 §4.2) ou
    qui servent à lire sans agir ; jamais pour une écriture qui expose, publie ou engage."""
    if not capabilities.context_has_capability(ctx.type, ctx.role, capability):
        raise ContextDenied(DENY_PERMISSION, MSG_FORBIDDEN)
    if ctx.type == CONTEXT_ORGANIZATION:
        holder = capabilities.Scope.of(ctx.scope_type, ctx.scope_id)
        if not capabilities.scope_allows(holder, capability, target_scope):
            raise ContextDenied(DENY_PERMISSION, MSG_FORBIDDEN)
        if not ignore_restrictions:
            denial = lifecycle.restriction_denial(capability, ctx.restriction_measures)
            if denial is not None:
                raise denial
    return ctx


def authorize_on(
    user, context_type, context_id, capability, allow_restricted=False, target_scope=None, ignore_restrictions=False,
) -> ActingContext:
    """Autorisation PAR OBJET : d'après le contexte détenteur de l'objet et le rôle réel de `user`,
    jamais d'après l'en-tête (ADR 0006, 6.4). Codes : DENY_RELATION, DENY_SECURITY, DENY_OBJECT_STATE,
    DENY_PERMISSION.

    `target_scope` (ADR 0010 §6.1) : périmètre de l'objet visé (`capabilities.Scope`), `None` = organisation entière.
    Pour une organisation, refus `DENY_PERMISSION` si le périmètre de l'appartenance ne le couvre pas
    (`authorize`), après le contrôle de capacité ; un `target_scope` mal formé est un refus. Sans objet pour les
    contextes personnel et prestataire (leur titulaire couvre tout son contexte).

    ÉCRITURES SENSIBLES : cette vérification se fait AVANT l'écriture, donc avant tout verrou. Un service qui
    modifie des données sensibles doit la refaire sous `transaction.atomic()`, juste avant d'écrire, pour
    qu'une révocation ou une suspension survenue entre-temps soit prise en compte (ADR 0006, 6.3)."""
    parsed = context_id if isinstance(context_id, uuid.UUID) else _safe_uuid(context_id)
    if context_type == CONTEXT_USER:
        if parsed is None or parsed != user.pk:
            raise ContextDenied(DENY_RELATION, MSG_NOT_MEMBER)
        ctx = ActingContext(user.pk, CONTEXT_USER, user.pk)
    elif context_type == CONTEXT_PROVIDER:
        provider_status = _provider_state(user.pk, parsed) if parsed is not None else None
        if provider_status is None:
            raise ContextDenied(DENY_RELATION, MSG_NOT_MEMBER)
        if provider_status != ProviderProfile.STATUS_ACTIVE:
            raise ContextDenied(DENY_OBJECT_STATE, MSG_PROVIDER_ARCHIVED)
        ctx = ActingContext(user.pk, CONTEXT_PROVIDER, parsed)
    elif context_type == CONTEXT_ORGANIZATION:
        state = _membership_state(user.pk, parsed) if parsed is not None else None
        if state is None:
            raise ContextDenied(DENY_RELATION, MSG_NOT_MEMBER)
        _check_organization_state(state[1], state[2], capability)
        ctx = ActingContext(
            user.pk, CONTEXT_ORGANIZATION, parsed, state[0], scope_type=state[3], scope_id=state[4],
            restriction_measures=tuple(sorted(capabilities.parse_measures(state[2]))),
        )
    else:
        raise ContextDenied(DENY_CONTEXT, MSG_MALFORMED)
    if not allow_restricted:
        _ensure_actor_usable(user, capability)
    return authorize(ctx, capability, target_scope=target_scope, ignore_restrictions=ignore_restrictions)


def can(user_id, context_type, context_id, capability, target_scope=None, ignore_restrictions=False) -> bool:
    """Variante sans exception d'`authorize_on` pour les autres domaines et les sérialiseurs (`target_scope` et
    `ignore_restrictions` : voir `authorize_on` et `authorize`)."""
    if user_id is None:
        return False
    # `authorize_on` n'utilise que `user.pk` (l'état du compte est relu en base par la garde).
    stub = User(pk=_safe_uuid(user_id))
    if stub.pk is None:
        return False
    try:
        authorize_on(
            stub, context_type, context_id, capability, target_scope=target_scope,
            ignore_restrictions=ignore_restrictions,
        )
    except ContextDenied:
        # Seul un refus est un « non » ; un périmètre visé mal formé est déjà un refus (`scope_allows`), et toute autre
        # exception (capacité inconnue…) est une erreur de programmation qui doit remonter.
        return False
    return True


def _safe_uuid(value) -> Optional[uuid.UUID]:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


# --- Brique DRF ------------------------------------------------------------------------------

class ActingContextMixin:
    """Pour les vues « sensibles au contexte » : `self.acting_context` résout l'en-tête (une fois) et
    `self.authorize_capability('offer.publish')` contrôle la capacité.

    RÈGLE (ADR 0006, 6.4) : à la CRÉATION et pour les listes « de mon contexte », on utilise l'en-tête
    (`acting_context`, `authorize_capability`). Sur un OBJET EXISTANT, on autorise d'après le contexte auquel
    appartient réellement l'objet, avec `authorize_object`, qui ignore l'en-tête : sinon un membre éditeur de A
    et analyste de B pourrait agir sur un objet de B en présentant l'en-tête de A (IDOR). Écriture sensible : refaire
    `authorize_on` sous `transaction.atomic()` dans le service."""

    @property
    def acting_context(self) -> ActingContext:
        return get_acting_context(self.request)

    def authorize_capability(self, capability) -> ActingContext:
        return authorize(self.acting_context, capability)

    def authorize_object(self, obj_context_type, obj_context_id, capability) -> ActingContext:
        """Autorisation d'après le contexte détenteur de l'objet ; l'en-tête `X-Context` est ignoré."""
        return authorize_on(self.request.user, obj_context_type, obj_context_id, capability)


def capability_permission(capability):
    """Fabrique une classe de permission DRF : authentifié, contexte résolu, capacité détenue.
    Les refus sont des 403 portant un code `DENY_*`."""

    class HasContextCapability(permissions.BasePermission):
        def has_permission(self, request, view):
            if not (request.user and request.user.is_authenticated):
                return False
            authorize(get_acting_context(request), capability)  # la résolution applique la garde du compte
            return True

    HasContextCapability.acting_context_capability = capability
    HasContextCapability.__name__ = f"HasContextCapability[{capability}]"
    return HasContextCapability


# --- Liste des contextes disponibles -----------------------------------------------------------

@dataclass(frozen=True)
class AvailableContext:
    type: str
    id: uuid.UUID
    name: str
    role: Optional[str]
    org_type: Optional[str]
    photo: Optional[str]  # URL relative du média, ou None
    capabilities: tuple  # capacités RÉELLEMENT exerçables (rôle, périmètre, cycle de vie, suspension, mesures)
    migrated_from_business: bool
    status: str  # `results` : toujours ACTIVE ; `unavailable` : dérivé (SUSPENDED ou ARCHIVED), déprécié (contrat §1.1)
    # Revue de création en cours (ADR 0010 D8) : lue pour la clé `governance` des seuls éléments ORGANIZATION de
    # `results` (contrat §7.6).
    under_review: bool = False
    # État de gouvernance (ADR 0010 D9) : même clé `governance`, mêmes éléments.
    primary_admin_state: str = Organization.PRIMARY_ADMIN_OK
    # Cycle de vie et restrictions (ADR 0011, contrat L1-17 §1.2) : éléments ORGANIZATION seulement.
    lifecycle_status: str = capabilities.LIFECYCLE_ACTIVE
    measures: tuple = ()  # mesures des restrictions effectives, triées
    suspended: bool = False
    restricted_capabilities: tuple = ()  # retirées par les seules mesures ciblées (QD-1), disjointes de `capabilities`
    lifecycle_origin: Optional[str] = None  # `MEMBERS`, `CONNECTE_PLUS`, `AUTOMATIC` ; nul sans `org.view_restrictions`


# Colonnes lues pour décrire un contexte d'organisation (rien d'autre ; le type de périmètre règle les capacités affichées).
_CONTEXT_FIELDS = (
    'role', 'scope_type', 'scope_id', 'organization__id', 'organization__name', 'organization__org_type',
    'organization__logo',
    'organization__legacy_business_profile_id', 'organization__lifecycle_status',
    'organization__lifecycle_reason', 'organization__active_restriction_measures',
    'organization__public_visibility_blocked', 'organization__creation_review_status',
    'organization__primary_admin_state',
)


def _organization_context(membership, status_value) -> AvailableContext:
    """Élément ORGANIZATION de `contexts/` : capacités exerçables par la MÊME règle que les routes
    (`capabilities.exercisable_capabilities`), et celles que les seules mesures ciblées retirent."""
    org = membership.organization
    measures = capabilities.parse_measures(org.active_restriction_measures)
    scope = (membership.scope_type, membership.scope_id)
    origin = lifecycle.lifecycle_origin(org.lifecycle_reason) if lifecycle.role_sees_origin(membership.role) else None
    return AvailableContext(
        type=CONTEXT_ORGANIZATION, id=org.pk, name=org.name, role=membership.role, org_type=org.org_type,
        photo=org.logo.url if org.logo else None,
        capabilities=tuple(capabilities.exercisable_capabilities(membership.role, scope, org.lifecycle_status, measures)),
        migrated_from_business=org.legacy_business_profile_id is not None, status=status_value,
        under_review=org.creation_review_status == Organization.CREATION_REVIEW_PENDING,
        primary_admin_state=org.primary_admin_state, lifecycle_status=org.lifecycle_status,
        measures=tuple(sorted(measures)), suspended=capabilities.MEASURE_FULL_SUSPENSION in measures,
        restricted_capabilities=tuple(capabilities.restricted_capabilities(membership.role, scope, measures)),
        lifecycle_origin=origin,
    )


def get_contexts_for_user(user) -> list:
    """Contextes que `user` peut activer : personnel, prestataire s'il est actif, organisations OPÉRATIONNELLES dont il
    est membre actif (cycle de vie `ACTIVE` ou `DORMANT` ET sans suspension totale ; une restriction ciblée ne retire pas
    l'organisation), par nom. Deux requêtes, quel que soit le nombre d'organisations."""
    result = [AvailableContext(
        type=CONTEXT_USER, id=user.pk, name=user.full_name, role=None, org_type=None,
        photo=user.photo.url if user.photo else None,
        capabilities=tuple(capabilities.capabilities_for_context(CONTEXT_USER)), migrated_from_business=False,
        status='ACTIVE',
    )]
    provider = ProviderProfile.objects.filter(user_id=user.pk, status=ProviderProfile.STATUS_ACTIVE).first()
    if provider is not None:
        result.append(AvailableContext(
            type=CONTEXT_PROVIDER, id=provider.pk, name=provider.display_name, role=None, org_type=None,
            photo=user.photo.url if user.photo else None,
            capabilities=tuple(capabilities.capabilities_for_context(CONTEXT_PROVIDER)),
            migrated_from_business=False, status='ACTIVE',
        ))
    memberships = (
        Membership.objects.filter(
            user_id=user.pk, status=Membership.STATUS_ACTIVE,
            organization__lifecycle_status__in=capabilities.OPERATIONAL_LIFECYCLES,
        ).select_related('organization').only(*_CONTEXT_FIELDS).order_by(Lower('organization__name'), 'organization_id')
    )
    for membership in memberships:
        # La suspension se lit dans le résumé dénormalisé, en Python (jamais filtrée en SQL).
        if capabilities.MEASURE_FULL_SUSPENSION in capabilities.parse_measures(
            membership.organization.active_restriction_measures,
        ):
            continue
        result.append(_organization_context(membership, 'ACTIVE'))
    return result


def get_unavailable_organizations(user) -> list:
    """Organisations dont `user` est membre ACTIF et qui sont en fermeture, archivées ou suspendues (contrat L1-17 §1.2,
    clé `unavailable`). Elles ne sont jamais des contextes activables ; les capacités servies sont celles réellement
    exerçables (`org.leave`, et selon l'état `org.view_restrictions`, `org.archive`…). Une requête (jointure), tri par nom
    insensible à la casse puis identifiant. Ni motif, ni date, ni auteur, ni liste de membres (règle 10) : seuls l'état et
    l'origine de la dernière transition (administrateurs seulement) sont exposés. Une organisation `ERASED` n'est jamais
    servie."""
    memberships = (
        Membership.objects.filter(user_id=user.pk, status=Membership.STATUS_ACTIVE)
        .exclude(organization__lifecycle_status=capabilities.LIFECYCLE_ERASED)
        .filter(
            ~Q(organization__lifecycle_status__in=capabilities.OPERATIONAL_LIFECYCLES)
            | Q(organization__public_visibility_blocked=True)
        )
        .select_related('organization').only(*_CONTEXT_FIELDS)
        .order_by(Lower('organization__name'), 'organization_id')
    )
    result = []
    for membership in memberships:
        org = membership.organization
        suspended = capabilities.MEASURE_FULL_SUSPENSION in capabilities.parse_measures(org.active_restriction_measures)
        if org.lifecycle_status in capabilities.OPERATIONAL_LIFECYCLES and not suspended:
            continue  # simple masquage de visibilité : l'organisation reste un contexte activable
        result.append(_organization_context(membership, lifecycle.legacy_status(org)))
    return result

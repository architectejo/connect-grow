"""Organisations et équipes : cycle de vie, appartenances, invariants (ADR 0006, sections 5 et 7).

Aucun service de ce module ne reçoit de plan, de prix ni d'entitlement (règle 2). Le quota de membres d'équipe
(`CAP-TEAM-MEMBER`, ECA-03 Q3, ADR 0012) est appliqué au seul point d'accroissement (`_activate_membership`) par la
passerelle neutre `platform_core.quotas`, qui ne renvoie qu'une limite chiffrée, APRÈS l'autorisation : un quota
n'est jamais une permission. Toute écriture d'équipe se fait dans `transaction.atomic()`,
sous verrou de ligne sur l'organisation (`select_for_update`, effectif sous MySQL ; SQLite sérialise
déjà les écrivains), avec son `AuditLog` synchrone (contexte = l'organisation) et son événement outbox
dans la même transaction. Les `details` d'audit et les charges utiles d'événements ne contiennent que
des UUID et des codes : jamais de nom, d'e-mail ni de téléphone.

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
import re
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional
from uuid import UUID

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files import File
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.db.models.functions import Lower
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ErrorDetail

from apps.common.contexts import (
    CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER, DENY_PERMISSION, DENY_RELATION, DENY_SECURITY, ContextDenied,
)
from apps.common.exception_handler import CodedAPIException
from apps.common.image_uploads import validate_uploaded_image
from apps.common.utils import parse_uuid
from apps.moderation import services as moderation_services
from apps.moderation.services import record_audit
from apps.platform_core import quotas
from apps.platform_core.services import publish_event

from . import capabilities, lifecycle
from .capabilities import ROLE_OWNER, ROLES
from .models import (
    IdentitySettings, KycDocument, Membership, Organization, OrganizationCategory, OrganizationInvitation,
    OrganizationNameChangeRequest, OrganizationNameHistory, ORG_TYPES, ProviderProfile, User,
)
from .throttles import FailureLimiter

NAME_MIN_LENGTH = 2
NAME_MAX_LENGTH = 255
DESCRIPTION_MAX_LENGTH = 2000
NIF_MAX_LENGTH = 50

# Types de changement portés par `identity.membership_changed`.
CHANGE_ADDED = 'added'
CHANGE_ROLE_CHANGED = 'role_changed'
CHANGE_REVOKED = 'revoked'
CHANGE_REACTIVATED = 'reactivated'

# Raisons portées par `identity.seller_context_status_changed`.
STATUS_REASON_SUSPENDED = 'suspended'
STATUS_REASON_REACTIVATED = 'reactivated'
STATUS_REASON_ARCHIVED = 'archived'
# Raisons additives du cycle de vie (ADR 0011 §7) : la synchronisation de visibilité recalcule sans les lire.
STATUS_REASON_CLOSING = 'closing'
STATUS_REASON_DORMANT = 'dormant'
STATUS_REASON_RESUMED = 'resumed'
STATUS_REASON_RESTORED = 'restored'
STATUS_REASON_OWNERS_CHANGED = 'owners_changed'
STATUS_REASON_CREATION_REVIEW_CLEARED = 'creation_review_cleared'

# Changements portés par `identity.organization_governance_changed` (ADR 0010 §7).
GOVERNANCE_CREATION_REVIEW = 'creation_review'
GOVERNANCE_CREATION_REVIEW_CLEARED = 'creation_review_cleared'
GOVERNANCE_PRIMARY_ADMIN_MISSING = 'primary_admin_missing'
GOVERNANCE_PRIMARY_ADMIN_RESTORED = 'primary_admin_restored'

# Origine d'un changement d'état de gouvernance (audit `ORG_PRIMARY_ADMIN_STATE_CHANGED`, `cause=`).
STATE_CAUSE_MEMBERSHIP = 'membership'  # siège d'administrateur principal : départ, retrait, rôle, nomination
STATE_CAUSE_ACCOUNT = 'account'  # désactivation (sanction bloquante comprise) ou réactivation d'un compte
STATE_CAUSE_SYNC = 'sync'  # rattrapage de la commande `sync_organization_governance`
STATE_CAUSE_RESTORATION = 'restoration'  # revérification de la gouvernance à la restauration (ADR 0011 §6.6)

REVIEW_CREATION_PERMISSION = 'identity.review_organization_creation'

# Opérations qui touchent un siège d'administrateur principal : ressaisie du mot de passe (ADR 0008 §8.2, amendé par
# ADR 0010 §9.2 : la promotion vers OWNER et le transfert passent par une nomination, `governance.py`).
REAUTH_DEMOTE_OWNER = 'demote_owner'
# Compteur d'échecs de ressaisie, par compte appelant (le compteur est celui de l'attaquant, pas d'une victime).
REAUTH_FAILURES = FailureLimiter('org_reauth', threshold=5)


class OrganizationError(CodedAPIException):
    """Refus métier d'équipe ou d'organisation : code en minuscules (ADR 0006, A14)."""

    def __init__(self, detail, code, status_code=status.HTTP_409_CONFLICT):
        super().__init__(detail, code, status_code)


def _is_suspended(organization) -> bool:
    """Suspension totale en vigueur, lue dans le résumé dénormalisé (aucune requête)."""
    return capabilities.MEASURE_FULL_SUSPENSION in capabilities.parse_measures(organization.active_restriction_measures)


def _last_owner_error(organization=None):
    """Refus `last_owner`. Pour une organisation en suspension totale (le seul administrateur principal ne peut ni
    partir ni changer de rôle), le message explique l'issue : attendre la levée de la suspension ou contacter le
    support."""
    if organization is not None and _is_suspended(organization):
        return OrganizationError(
            "Cette organisation est suspendue et vous en êtes le seul administrateur principal : vous ne pouvez pas "
            "la quitter ni changer votre rôle tant que la suspension n'est pas levée. Attendez la levée de la "
            "suspension ou contactez le support.",
            'last_owner',
        )
    return OrganizationError("Une organisation doit garder au moins un administrateur principal.", 'last_owner')


def use_primary_admin_nomination_error():
    """`PATCH role=OWNER` (contrat §7.2, ADR 0010 D5) : un administrateur principal ne se nomme que par une
    nomination acceptée par la personne proposée (jamais par un changement de rôle direct, Q21)."""
    return OrganizationError(
        "Pour nommer un administrateur principal, utilisez une nomination.", 'use_primary_admin_nomination',
        status.HTTP_400_BAD_REQUEST,
    )


def primary_admin_change_requires_verification_error():
    """D7 (ADR 0010) : dans une organisation à vérification renforcée, le changement de rôle d'un AUTRE administrateur
    principal relève de l'équipe Vérification (conflit d'autorité, L1-02e)."""
    return OrganizationError(
        "Dans cette organisation, le changement de rôle d'un administrateur principal doit être traité par l'équipe "
        "Connecte+. Aucun changement n'a été fait.",
        'primary_admin_change_requires_verification',
    )


def _ensure_primary_admin_change_allowed(actor, organization, membership):
    """D7 : cible actuellement OWNER et différente de l'acteur, organisation à vérification renforcée (niveau
    EFFECTIF, catégories sensibles comprises) : 409. Se rétrograder soi-même reste permis."""
    from .governance import requires_enhanced_verification

    if (
        membership.role == ROLE_OWNER and membership.user_id != actor.pk
        and requires_enhanced_verification(organization)
    ):
        raise primary_admin_change_requires_verification_error()


def _last_effective_owner_error():
    return OrganizationError(
        "Cette opération laisserait l'organisation sans administrateur principal actif alors qu'elle a des offres "
        "actives. Désignez d'abord un autre administrateur principal.",
        'last_effective_owner',
    )


# --- Réglages ---------------------------------------------------------------------

def get_identity_settings() -> IdentitySettings:
    return IdentitySettings.get_solo()


# --- Lectures sans effet de bord ------------------------------------------------------

def count_active_owners(organization_id) -> int:
    return Membership.objects.filter(
        organization_id=organization_id, role=ROLE_OWNER, status=Membership.STATUS_ACTIVE,
    ).count()


def count_active_members(organization_id) -> int:
    """Sièges occupés d'une organisation (quota `CAP-TEAM-MEMBER`, ECA-03) : appartenances `ACTIVE`, propriétaire
    compris. Les invitations en attente ne comptent pas."""
    return Membership.objects.filter(organization_id=organization_id, status=Membership.STATUS_ACTIVE).count()


def effective_owner_ids_by_organization(organization_ids) -> dict:
    """`{organisation: {comptes}}` : propriétaires EFFECTIFS (ADR 0008 §9, R-L8) = appartenance `OWNER` `ACTIVE`
    dont le compte est actif et sans sanction bloquante. Définition UNIQUE, partagée avec la visibilité publique
    (`sellers.get_seller_context_public_flags`). Deux requêtes, quel que soit le nombre d'organisations ; une
    organisation sans propriétaire effectif est absente du résultat."""
    owners = {}
    for organization_id, user_id in Membership.objects.filter(
        organization_id__in=list(organization_ids), role=ROLE_OWNER, status=Membership.STATUS_ACTIVE,
        user__is_active=True,
    ).values_list('organization_id', 'user_id'):
        owners.setdefault(organization_id, set()).add(user_id)
    everyone = set().union(*owners.values()) if owners else set()
    restricted = moderation_services.get_restricted_user_ids(everyone) if everyone else set()
    result = {}
    for organization_id, users in owners.items():
        effective = users - restricted
        if effective:
            result[organization_id] = effective
    return result


def _effective_owner_ids(organization_id) -> set:
    return effective_owner_ids_by_organization([organization_id]).get(organization_id, set())


def count_effective_owners(organization_id) -> int:
    return len(_effective_owner_ids(organization_id))


# --- État de gouvernance (ADR 0010 D9, Q17) -------------------------------------------

def refresh_primary_admin_state(organization, actor, cause=STATE_CAUSE_MEMBERSHIP) -> bool:
    """Aligne `primary_admin_state` sur la définition unique de l'administrateur principal EFFECTIF. Dans la
    transaction de l'appelant, organisation verrouillée. Ne touche NI au statut (la suspension se cumule et n'est
    jamais levée) NI aux rôles : aucune promotion automatique (Q17). À chaque changement réel (mise à jour
    conditionnelle, donc idempotent) : `primary_admin_missing_since` posé ou effacé, audit
    `ORG_PRIMARY_ADMIN_STATE_CHANGED` et événement `identity.organization_governance_changed`. La visibilité des offres
    est publiée par l'appelant (`seller_context_status_changed`), APRÈS cet appel. Renvoie vrai si l'état a changé."""
    missing = count_effective_owners(organization.pk) == 0
    old, new = Organization.PRIMARY_ADMIN_OK, Organization.PRIMARY_ADMIN_MISSING
    if not missing:
        old, new = new, old
    now = timezone.now()
    since = now if missing else None
    changed = Organization.objects.filter(pk=organization.pk, primary_admin_state=old).update(
        primary_admin_state=new, primary_admin_missing_since=since, updated_at=now,
    )
    if not changed:
        return False
    organization.primary_admin_state, organization.primary_admin_missing_since = new, since
    record_audit(
        actor, 'ORG_PRIMARY_ADMIN_STATE_CHANGED', target=organization, details=f"old={old}; new={new}; cause={cause}",
        context=(CONTEXT_ORGANIZATION, organization.pk),
    )
    _publish_governance_change(
        organization, GOVERNANCE_PRIMARY_ADMIN_MISSING if missing else GOVERNANCE_PRIMARY_ADMIN_RESTORED, actor,
    )
    return True


def lock_organizations_led_by(user_id) -> list:
    """Organisations dont ce compte occupe un siège d'administrateur principal (appartenance `OWNER` `ACTIVE`),
    verrouillées dans un ordre stable. À appeler dans une transaction, AVANT de verrouiller ou d'écrire le compte
    (ordre unique de l'ADR 0010 §11 : organisations, puis comptes)."""
    ids = Membership.objects.filter(
        user_id=user_id, role=ROLE_OWNER, status=Membership.STATUS_ACTIVE,
    ).values_list('organization_id', flat=True)
    return [_lock_organization(organization_id) for organization_id in sorted(ids, key=str)]


def count_active_memberships(user_id) -> int:
    """Appartenances ACTIVE du compte, QUEL QUE SOIT le cycle de vie et les restrictions de l'organisation (base du
    plafond technique, ADR 0010 D8, correction S5) : créer puis archiver ne le contourne pas, une suspension ne libère
    rien, et la liste `unavailable` de `contexts/` est bornée elle aussi. Seul un départ libère une place. (ADR 0011
    §6.1 excluait `ARCHIVED` : écart assumé, ce serait rouvrir le contournement S5 ; à confirmer.)"""
    return Membership.objects.filter(user_id=user_id, status=Membership.STATUS_ACTIVE).count()


def is_organization_operational(organization) -> bool:
    """Organisation « opérationnelle » (ADR 0011 §6.1, point unique) : elle accepte de nouvelles obligations
    (invitations, nominations, création d'appartenance) : cycle de vie `ACTIVE` ou `DORMANT` et pas de suspension
    totale."""
    return (
        organization is not None and lifecycle.is_operational(organization) and not _is_suspended(organization)
    )


def get_active_role(user_id, organization_id):
    """Rôle d'un compte dans une organisation, ou None s'il n'a pas d'appartenance active. Aucun cache :
    une révocation est effective à l'appel suivant (R11)."""
    if user_id is None or organization_id is None:
        return None
    return Membership.objects.filter(
        user_id=user_id, organization_id=organization_id, status=Membership.STATUS_ACTIVE,
    ).values_list('role', flat=True).first()


# --- Garde-fous internes ----------------------------------------------------------------

def _lock_organization(organization_id) -> Organization:
    """Charge l'organisation sous verrou. Inexistante = même refus qu'un non-membre (pas d'oracle)."""
    try:
        return Organization.objects.select_for_update().get(pk=organization_id)
    except (Organization.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        raise ContextDenied(DENY_RELATION, "Vous n'êtes pas membre de cette organisation.")


def _ensure_organization_usable(organization, capability):
    """État de l'organisation pour cette capacité : règle unique `capabilities.organization_gate` (suspension totale,
    puis cycle de vie), sans exception d'`allow_*` : seules les tables de capacités permises ouvrent quelque chose."""
    denial = lifecycle.gate_denial(capability, organization.lifecycle_status, organization.active_restriction_measures)
    if denial is not None:
        raise denial


def _authorize_member(actor, organization, capability, state_exempt_read=False) -> Membership:
    """Appartenance active de l'acteur, état de l'organisation, état du compte puis capacité, dans cet
    ordre. Un acteur désactivé ou restreint est refusé (`DENY_SECURITY`), sauf pour la sortie volontaire
    (`org.leave`). `state_exempt_read` : UNIQUE exception, réservée à la LECTURE de l'état de vérification et de la liste
    des pièces, qui restent lisibles pour une organisation suspendue, en fermeture ou archivée (ADR 0006 T4 n°8, non
    amendé par l'ADR 0011) ; les écritures passent toujours par la garde. `is_staff` et `is_superuser` n'ouvrent rien (ADR 0006, A5). Périmètre (ADR 0010 D3, fermé par
    défaut) : une appartenance limitée à une ville ou une unité n'exerce aucune capacité de niveau organisation
    (`DENY_PERMISSION`), sauf `org.leave`."""
    membership = Membership.objects.filter(
        organization=organization, user_id=actor.pk, status=Membership.STATUS_ACTIVE,
    ).first()
    if membership is None:
        raise ContextDenied(DENY_RELATION, "Vous n'êtes pas membre de cette organisation.")
    if not state_exempt_read:
        _ensure_organization_usable(organization, capability)
    if capability != 'org.leave' and (not actor.is_active or moderation_services.is_user_restricted(actor.pk)):
        raise ContextDenied(DENY_SECURITY, "Votre compte ne permet pas cette action.")
    if not capabilities.role_has_capability(membership.role, capability):
        raise ContextDenied(DENY_PERMISSION, "Votre rôle ne permet pas cette action.")
    if not capabilities.scope_allows(membership_scope(membership), capability):
        raise ContextDenied(DENY_PERMISSION, "Votre périmètre ne permet pas cette action.")
    if not state_exempt_read:
        # Contrôle 6 : restriction ciblée (`DENY_RESTRICTION`), APRÈS le rôle et le périmètre (ADR 0011 §4.2).
        denial = lifecycle.restriction_denial(capability, organization.active_restriction_measures)
        if denial is not None:
            raise denial
    return membership


def _unavailable_user_error():
    """Réponse unique et neutre quand un compte ne peut pas être ciblé : inconnu, inactif, restreint ou
    au plafond. Même code, même statut, même message : elle ne révèle pas l'état du compte."""
    return OrganizationError(
        "Ce compte ne peut pas être ajouté ou modifié dans l'organisation.", 'user_unavailable',
        status.HTTP_400_BAD_REQUEST,
    )


def _ensure_target_available(user_id):
    """Cible active et non restreinte, sinon réponse neutre."""
    if not User.objects.filter(pk=user_id, is_active=True).exists() or moderation_services.is_user_restricted(user_id):
        raise _unavailable_user_error()


def _validate_role(role):
    if role not in ROLES:
        raise serializers.ValidationError({'role': ["Rôle inconnu."]})


SCOPE_NOT_AVAILABLE_MESSAGE = "Ce périmètre n'est pas encore disponible."


def _validate_scope(scope) -> capabilities.Scope:
    """Périmètre fourni en entrée d'API (contrat L1-01 §7.1 et §7.2). `None` (absent ou nul) : renvoie `None`, à
    l'appelant de choisir le défaut. Seule valeur acceptée en V1 : exactement `{"type": "ORGANIZATION", "id": null}`
    (les deux clés, rien d'autre) ; toute autre valeur (type réservé `CITY` ou `UNIT`, identifiant non nul, clé
    manquante ou en trop, forme invalide) : erreur de champ 400 `{"scope": [...]}` (ADR 0010 §6.1)."""
    if scope is None:
        return None
    if (
        isinstance(scope, dict) and set(scope) == {'type', 'id'}
        and scope['type'] in capabilities.ACTIVE_SCOPE_TYPES and scope['id'] is None
    ):
        return capabilities.Scope(scope['type'], None)
    raise serializers.ValidationError({'scope': [SCOPE_NOT_AVAILABLE_MESSAGE]})


def membership_scope(membership) -> capabilities.Scope:
    """Périmètre d'une appartenance (ou d'une invitation : mêmes champs)."""
    return capabilities.Scope.of(membership.scope_type, membership.scope_id)


def _can_manage_member(actor_membership, membership) -> bool:
    """L'acteur peut agir sur ce membre : il peut gérer son rôle ET son périmètre couvre celui du membre."""
    return capabilities.can_delegate(
        actor_membership.role, membership_scope(actor_membership), membership.role, membership_scope(membership),
    )


def _get_membership(organization, user_id) -> Membership:
    membership = Membership.objects.filter(organization=organization, user_id=user_id).first()
    if membership is None:
        raise OrganizationError("Ce compte n'est pas membre de l'organisation.", 'member_not_found', 404)
    return membership


def _event_payload(organization, membership, change, old_role, new_role, actor, via=None, confirmed=False):
    """Charge utile de `identity.membership_changed` (v1). `via` (clé additive, ADR 0008 §6) n'est présente que
    pour une appartenance obtenue par invitation ; `confirmed` (clé additive, L1-01-B7) seulement pour une entrée
    après confirmation d'une invitation Administrateur (la personne reçoit alors la seule notification « accès
    confirmé », pas celle d'ajout)."""
    payload = {
        'organization_id': str(organization.pk), 'user_id': str(membership.user_id), 'change': change,
        'old_role': old_role or None, 'new_role': new_role or None,
        'actor_id': str(actor.pk) if actor is not None else None,
    }
    if via:
        payload['via'] = via
    if confirmed:
        payload['confirmed'] = True
    return payload


def _publish_membership_change(
    organization, membership, change, old_role, new_role, actor, via=None, confirmed=False,
):
    publish_event(
        'identity.membership_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload=_event_payload(
            organization, membership, change, old_role, new_role, actor, via=via, confirmed=confirmed,
        ),
    )


def _scope_code(scope) -> str:
    """`TYPE:uuid` ou `ORGANIZATION:-` pour l'audit (codes et UUID seulement)."""
    return f"{scope.type}:{scope.id or '-'}"


def _audit_membership(
    actor, action, organization, membership, old_role, new_role, reauth=False, orphaned=False, extra='',
    old_scope=None,
):
    details = (
        f"organization={organization.pk}; user={membership.user_id}; "
        f"old_role={old_role or '-'}; new_role={new_role or '-'}"
    )
    scope_type = getattr(membership, 'scope_type', capabilities.SCOPE_ORGANIZATION)
    if new_role and scope_type != capabilities.SCOPE_ORGANIZATION:
        # ADR 0010 §8 : le périmètre n'est tracé que s'il n'est pas l'organisation entière (codes et UUID seulement).
        details += f"; scope_type={scope_type}; scope_id={membership.scope_id}"
    if old_scope is not None and old_scope != membership_scope(membership):
        # Changement de périmètre : ancien et nouveau toujours tracés (ADR 0010 §8).
        details += f"; old_scope={_scope_code(old_scope)}; new_scope={_scope_code(membership_scope(membership))}"
    if reauth:
        details += "; reauth=true"
    if orphaned:
        details += "; orphaned=true"
    if extra:
        details += f"; {extra}"
    record_audit(
        actor, action, target=membership, details=details, context=(CONTEXT_ORGANIZATION, organization.pk),
    )


ACCOUNT_REVIEW_REQUIRED_MESSAGE = (
    "Votre compte doit être examiné par l'équipe Connecte+ avant de créer ou de rejoindre d'autres organisations."
)


# Motifs internes d'un refus `account_review_required` (audit seulement, jamais renvoyés).
ACCOUNT_REVIEW_HARD_LIMIT = 'hard_limit'
ACCOUNT_REVIEW_PENDING_REVIEWS = 'pending_reviews'
# Actions d'audit des refus : file du personnel (admin du journal, filtre « action »), une ligne par compte et par
# fenêtre de revue (ADR 0010 D8, correction S5).
ACCOUNT_REVIEW_AUDIT_ACTIONS = {
    ACCOUNT_REVIEW_HARD_LIMIT: 'ORG_CREATION_REFUSED_ACCOUNT_REVIEW',
    ACCOUNT_REVIEW_PENDING_REVIEWS: 'ORG_CREATION_REFUSED_PENDING_REVIEWS',
}


def account_review_required_error(reason=ACCOUNT_REVIEW_HARD_LIMIT):
    """Refus NEUTRE (ADR 0010 D8, Q22) : ni chiffre, ni mot « limite », ni conseil de quitter une organisation (ce
    serait révéler un seuil). Contrat §7.5. `reason` (interne) sert à la seule journalisation : la réponse est
    identique quel que soit le motif."""
    error = OrganizationError(ACCOUNT_REVIEW_REQUIRED_MESSAGE, 'account_review_required')
    error.account_review_reason = reason
    return error


def record_account_review_refusal(user, reason):
    """Journalise un refus `account_review_required` HORS de la transaction refusée (sinon la trace serait annulée
    avec elle) : action par motif, acteur et cible = le compte, `details` sans chiffre. Une seule ligne par compte et
    par fenêtre de revue (`org_creation_review_window_days`) : le journal reste une file lisible, pas un compteur
    qu'un compte remplirait en insistant."""
    action = ACCOUNT_REVIEW_AUDIT_ACTIONS.get(reason)
    if action is None or user is None:
        return
    since = timezone.now() - timedelta(days=get_identity_settings().org_creation_review_window_days)
    if moderation_services.has_audit_since(user.pk, action, user.pk, since):
        return
    record_audit(user, action, target=user, details=f"{reason}=true")


def _lock_account(user_id):
    """Verrou de ligne du compte (effectif sous MySQL ; SQLite sérialise déjà les écrivains)."""
    User.objects.select_for_update().filter(pk=user_id).first()


def _ensure_under_hard_limit(user_id):
    """Plafond TECHNIQUE caché d'appartenances actives par compte (`max_memberships_hard_limit`, règle 11) : borne de
    sûreté des listes non paginées (`contexts/`), jamais présentée comme une limite. Le compte est verrouillé pour que
    deux créations ou acceptations simultanées ne le dépassent pas ; ce verrou couvre aussi le comptage de la revue
    de création (ADR 0010 §11)."""
    _lock_account(user_id)
    if count_active_memberships(user_id) >= get_identity_settings().max_memberships_hard_limit:
        raise account_review_required_error()


def _ensure_pending_reviews_below_cap(creator_id):
    """Au plus `org_creation_review_max_pending` organisations EN REVUE (créées par ce compte, tous statuts) : au-delà,
    refus neutre `account_review_required` (décision du chef de projet, revue S5). Sous le verrou du compte."""
    pending = Organization.objects.filter(
        created_by_id=creator_id, creation_review_status=Organization.CREATION_REVIEW_PENDING,
    ).count()
    if pending >= get_identity_settings().org_creation_review_max_pending:
        raise account_review_required_error(ACCOUNT_REVIEW_PENDING_REVIEWS)


def _creation_needs_review(creator_id, now) -> bool:
    """Vrai si la création en cours est, sur la fenêtre glissante, au moins la N-ième du compte (N =
    `org_creation_review_threshold`) : organisations créées par ce compte, TOUS statuts (une organisation archivée ou
    suspendue compte : sinon créer puis archiver contournerait la revue). Appelée sous le verrou du compte."""
    settings_row = get_identity_settings()
    since = now - timedelta(days=settings_row.org_creation_review_window_days)
    previous = Organization.objects.filter(created_by_id=creator_id, created_at__gte=since).count()
    return previous + 1 >= settings_row.org_creation_review_threshold


_FORBIDDEN_NAME_CATEGORIES = ('Cc', 'Cf', 'Zl', 'Zp')


_CONFUSABLE_SCRIPTS = ('LATIN', 'CYRILLIC', 'GREEK')


def _mixes_scripts(name):
    """Vrai si le nom mêle plusieurs écritures aisément confondables (latin, cyrillique, grec) : « Rawbаnk »
    avec un « а » cyrillique imite « Rawbank » (homoglyphes). Ne détecte pas les collisions entre noms
    d'écritures homogènes (dette : modération, L1-01)."""
    scripts = set()
    for ch in name:
        if ch.isalpha():
            word = unicodedata.name(ch, '').split(' ', 1)[0]
            if word in _CONFUSABLE_SCRIPTS:
                scripts.add(word)
    return len(scripts) > 1


def normalize_name(name):
    """Forme canonique d'un nom d'organisation : NFKC, espaces multiples repliés, bords retirés. Retourne
    None si le nom contient un caractère de contrôle, de direction ou de largeur nulle (catégories
    Unicode Cc, Cf, Zl, Zp), ou qui mêle latin, cyrillique et grec (homoglyphes), qui permettraient d'usurper
    un nom visuellement."""
    if not isinstance(name, str):
        return None
    name = unicodedata.normalize('NFKC', name)
    if any(unicodedata.category(ch) in _FORBIDDEN_NAME_CATEGORIES for ch in name):
        return None
    if _mixes_scripts(name):
        return None
    return re.sub(r'\s+', ' ', name).strip()


def _error(message, code):
    return [ErrorDetail(message, code=code)]


def validate_category_ids(category_ids):
    """Catégories d'un contexte (organisation ou prestataire, ADR 0006 Q-F5) : liste facultative, vide
    permise, doublons ignorés, plafond réglable (`max_categories_per_context`). Retourne la liste d'UUID
    dédoublonnée ; lève `ValidationError({'category_ids': [...]})` code `unknown_category` ou
    `too_many_categories`."""
    from apps.catalog import services as catalog

    def fail(message, code):
        raise serializers.ValidationError({'category_ids': _error(message, code)})

    if category_ids is None:
        return []
    if not isinstance(category_ids, (list, tuple, set)):
        fail("Les catégories doivent former une liste.", 'unknown_category')
    parsed = [parse_uuid(c) for c in category_ids]
    if any(p is None for p in parsed):
        fail("Une catégorie est inconnue.", 'unknown_category')
    wanted = list(dict.fromkeys(parsed))
    if len(wanted) > get_identity_settings().max_categories_per_context:
        fail("Trop de catégories.", 'too_many_categories')
    if wanted and len(catalog.existing_category_ids(wanted)) != len(wanted):
        fail("Une catégorie est inconnue.", 'unknown_category')
    return wanted


def _check_description(description, errors):
    if description is None:
        description = ''
    if not isinstance(description, str):
        errors['description'] = _error("La description doit être un texte.", 'invalid_description')
    elif len(description) > DESCRIPTION_MAX_LENGTH:
        errors['description'] = _error(
            f"La description ne doit pas dépasser {DESCRIPTION_MAX_LENGTH} caractères.", 'invalid_description',
        )
    return description


def _check_nif(nif, errors):
    if nif is None:
        nif = ''
    if not isinstance(nif, str):
        errors['nif'] = _error("Le NIF doit être un texte.", 'invalid_nif')
    else:
        nif = nif.strip()
        if len(nif) > NIF_MAX_LENGTH:
            errors['nif'] = _error(f"Le NIF ne doit pas dépasser {NIF_MAX_LENGTH} caractères.", 'invalid_nif')
    return nif


def _check_name(name, errors):
    normalized = normalize_name(name)
    if normalized is None:
        errors['name'] = _error("Le nom contient un caractère non autorisé.", 'invalid_name')
        return ''
    if not NAME_MIN_LENGTH <= len(normalized) <= NAME_MAX_LENGTH:
        errors['name'] = _error(
            f"Le nom doit contenir de {NAME_MIN_LENGTH} à {NAME_MAX_LENGTH} caractères.", 'invalid_name',
        )
    return normalized


def _check_legal_name(legal_name, errors):
    """Dénomination légale (L1-20-B5) : chaîne vide permise ; sinon mêmes règles que le nom (`invalid_name`)."""
    if legal_name is None:
        return ''
    normalized = normalize_name(legal_name)
    if normalized is None:
        errors['legal_name'] = _error("La dénomination légale contient un caractère non autorisé.", 'invalid_name')
        return ''
    if normalized and not NAME_MIN_LENGTH <= len(normalized) <= NAME_MAX_LENGTH:
        errors['legal_name'] = _error(
            f"La dénomination légale doit contenir de {NAME_MIN_LENGTH} à {NAME_MAX_LENGTH} caractères.", 'invalid_name',
        )
    return normalized


NAME_LOCKED_MESSAGE = "Le nom est verrouillé depuis la vérification. Faites une demande de modification du nom."


def has_open_name_change(organization) -> bool:
    return OrganizationNameChangeRequest.objects.filter(
        organization=organization, status__in=OrganizationNameChangeRequest.OPEN_STATUSES,
    ).exists()


def has_verification_pieces(organization) -> bool:
    """Une pièce de vérification de l'organisation est validée ou en cours d'examen (ADR 0006 A13). Les pièces
    rattachées à une demande de changement de nom n'en font pas partie (`KycDocument.counting_q`)."""
    return KycDocument.objects.filter(
        KycDocument.counting_q(), organization=organization,
        status__in=(KycDocument.STATUS_VALIDE, KycDocument.STATUS_EN_ATTENTE),
    ).exists()


def name_is_locked(organization) -> bool:
    """Le nom (d'affichage ou légal) est verrouillé : badge de vérification (pièce validée ou en cours d'examen) OU demande
    de changement de nom en cours (ADR 0011 D9, A13 étendu). Deux requêtes au plus."""
    return has_verification_pieces(organization) or has_open_name_change(organization)


def record_name_history(organization, change_type, old_display, new_display, old_legal, new_legal, actor, request=None):
    """Ligne d'historique des noms (append-only), dans la transaction de l'appelant."""
    return OrganizationNameHistory.objects.create(
        organization=organization, change_type=change_type, old_display_name=old_display, new_display_name=new_display,
        old_legal_name=old_legal, new_legal_name=new_legal, request=request, applied_by=actor,
    )


def _check_categories(category_ids, errors):
    try:
        return validate_category_ids(category_ids)
    except serializers.ValidationError as exc:
        errors['category_ids'] = exc.detail['category_ids']
        return []


def _check_location(city_id, commune_id, errors):
    """Ville et commune (références `catalog`) : existence, et la commune appartient à la ville."""
    from apps.catalog import services as catalog

    if city_id is not None and not catalog.city_exists(city_id):
        errors['city_id'] = _error("Ville inconnue.", 'unknown_city')
    if commune_id is not None:
        if not catalog.commune_exists(commune_id):
            errors['commune_id'] = _error("Commune inconnue.", 'unknown_commune')
        elif city_id is not None and not catalog.commune_belongs_to_city(commune_id, city_id):
            errors['commune_id'] = _error("Cette commune n'appartient pas à la ville choisie.", 'unknown_commune')


def _check_logo(logo, errors):
    if logo is None:
        return
    if not isinstance(logo, File):
        errors['logo'] = _error("Le logo doit être un fichier image.", 'invalid_logo')
        return
    try:
        # Décodage réel (une image tronquée ou abîmée passe les contrôles d'en-tête) : refus ici en 400, jamais une erreur
        # au moment de l'écriture.
        validate_uploaded_image(logo)
    except DjangoValidationError as exc:
        errors['logo'] = [ErrorDetail(m, code='invalid_logo') for m in exc.messages]


def _validate_creation_input(name, org_type, description, nif, category_ids, city_id, commune_id, logo):
    errors = {}
    normalized = _check_name(name, errors)
    if not isinstance(org_type, str) or org_type not in ORG_TYPES:
        errors['org_type'] = _error("Type d'organisation inconnu.", 'invalid_org_type')
    description = _check_description(description, errors)
    nif = _check_nif(nif, errors)
    wanted = _check_categories(category_ids, errors)
    _check_location(city_id, commune_id, errors)
    _check_logo(logo, errors)
    if errors:
        raise serializers.ValidationError(errors)
    return normalized, description, nif, wanted


# --- Cycle de vie -------------------------------------------------------------------------

# Protection contre le double clic (L009-02) : même créateur, même nom (casse ignorée) et même type dans cette
# fenêtre => la création est idempotente (l'organisation existante est renvoyée, aucune autre n'est créée). Des
# homonymes espacés dans le temps restent autorisés (ADR 0006, A12). Limite : sans verrou, deux requêtes
# strictement simultanées peuvent encore passer ensemble (SQLite sérialise les écritures).
DUPLICATE_SUBMISSION_WINDOW_SECONDS = 10


def _recent_duplicate(creator, name, org_type):
    since = timezone.now() - timedelta(seconds=DUPLICATE_SUBMISSION_WINDOW_SECONDS)
    return Organization.objects.filter(
        created_by=creator, name__iexact=name, org_type=org_type, lifecycle_status=capabilities.LIFECYCLE_ACTIVE,
        created_at__gte=since,
    ).order_by('created_at').first()


def create_organization(
    creator, name, org_type, description='', nif='', category_ids=(), city_id=None, commune_id=None, logo=None,
) -> Organization:
    """Voir `create_organization_ex` ; renvoie l'organisation seule."""
    return create_organization_ex(
        creator, name, org_type, description=description, nif=nif, category_ids=category_ids, city_id=city_id,
        commune_id=commune_id, logo=logo,
    )[0]


def create_organization_ex(
    creator, name, org_type, description='', nif='', category_ids=(), city_id=None, commune_id=None, logo=None,
):
    """Crée une organisation dont `creator` devient propriétaire, en une seule transaction (R1 de la
    spec : si l'appartenance échoue, aucune organisation n'existe). Conditions : compte actif, téléphone
    de connexion vérifié, absence de restriction, plafond technique caché non atteint (409 `account_review_required`,
    neutre). Anti-abus (ADR 0010 D8) : au-delà du seuil interne de créations sur la fenêtre, l'organisation est créée
    (201 normal) mais retenue en revue (`creation_review_status = PENDING`) : utilisable par son équipe, absente de
    l'annuaire et des pages publiques jusqu'à la levée par le personnel ; au-delà de `org_creation_review_max_pending`
    organisations déjà en revue, refus neutre. Une double soumission idempotente ne crée rien et ne compte pas.
    Les refus `account_review_required` sont journalisés hors transaction (`record_account_review_refusal`).
    Renvoie `(organisation, créée)` : `créée` est faux pour une double soumission (le quota en rafale de la vue ne
    compte que les créations effectives)."""
    if not creator.is_active:
        raise ContextDenied(DENY_SECURITY, "Votre compte est désactivé.")
    if not creator.phone_verified:
        raise OrganizationError(
            "Vérifiez votre numéro de téléphone avant de créer une organisation.",
            'phone_verification_required', status.HTTP_403_FORBIDDEN,
        )
    if moderation_services.is_user_restricted(creator.pk):
        raise ContextDenied(DENY_SECURITY, "Votre compte fait l'objet d'une restriction.")
    name, description, nif, wanted_categories = _validate_creation_input(
        name, org_type, description, nif, category_ids, city_id, commune_id, logo,
    )

    organization = None
    try:
        with transaction.atomic():
            # Verrou du compte AVANT la recherche de doublon (correction S5) : deux soumissions simultanées du même
            # formulaire sont sérialisées, la seconde voit la première.
            _lock_account(creator.pk)
            duplicate = _recent_duplicate(creator, name, org_type)
            if duplicate is not None:
                return duplicate, False  # double soumission : réponse idempotente, rien n'est recréé
            _ensure_under_hard_limit(creator.pk)
            held = _creation_needs_review(creator.pk, timezone.now())
            if held:
                _ensure_pending_reviews_below_cap(creator.pk)
            organization = Organization(
                name=name, org_type=org_type, description=description, nif=nif,
                city_id=city_id, commune_id=commune_id, created_by=creator,
                creation_review_status=(
                    Organization.CREATION_REVIEW_PENDING if held else Organization.CREATION_REVIEW_NONE
                ),
            )
            if logo:
                organization.logo = logo
            _save_with_logo_check(organization)
            OrganizationCategory.objects.bulk_create([
                OrganizationCategory(organization=organization, category_id=cid) for cid in wanted_categories
            ])
            if wanted_categories:
                from .governance import raise_assurance_level_from_categories

                raise_assurance_level_from_categories(organization)
            membership = Membership.objects.create(
                organization=organization, user=creator, role=ROLE_OWNER, status=Membership.STATUS_ACTIVE,
                added_by=creator,
            )
            record_audit(
                creator, 'ORG_CREATED', target=organization, details=f"org_type={org_type}",
                context=(CONTEXT_ORGANIZATION, organization.pk),
            )
            _publish_membership_change(organization, membership, CHANGE_ADDED, None, ROLE_OWNER, creator)
            if held:
                # Ni le nombre de créations ni le seuil ne sont journalisés (Q22) : seulement le fait.
                record_audit(
                    creator, 'ORG_CREATION_HELD_FOR_REVIEW', target=organization, details="threshold_reached=true",
                    context=(CONTEXT_ORGANIZATION, organization.pk),
                )
                _publish_governance_change(organization, GOVERNANCE_CREATION_REVIEW, creator)
    except BaseException as exc:
        # Le fichier est écrit par `save()` avant la validation de la transaction : pas d'orphelin si elle
        # est annulée (limite : une transaction englobante annulée plus tard n'est pas détectable ici).
        _discard_logo(organization)
        reason = getattr(exc, 'account_review_reason', None)
        if reason is not None:
            record_account_review_refusal(creator, reason)
        raise
    return organization, True


def _save_with_logo_check(organization, **kwargs):
    """`save()` ré-encode le logo ; une image illisible qui aurait échappé à la validation devient un 400
    `invalid_logo` et non une erreur serveur. Le ré-encodage précède l'écriture : aucun fichier orphelin."""
    try:
        organization.save(**kwargs)
    except DjangoValidationError:
        raise serializers.ValidationError({'logo': _error("Fichier image invalide.", 'invalid_logo')})


def _discard_logo(organization):
    if organization is not None and organization.logo and organization.logo.name:
        try:
            organization.logo.storage.delete(organization.logo.name)
        except Exception:  # nettoyage au mieux, ne masque jamais l'erreur d'origine
            pass


# Champs d'identité modifiables par l'API (`org.edit_profile`). `org_type` est immuable (A13).
UPDATABLE_FIELDS = ('name', 'legal_name', 'description', 'logo', 'category_ids', 'city_id', 'commune_id', 'nif')


def _discard_stored_file(name, storage):
    if name:
        try:
            storage.delete(name)
        except Exception:  # nettoyage au mieux, ne masque jamais l'erreur d'origine
            pass


def _set_categories(organization, wanted):
    OrganizationCategory.objects.filter(organization=organization).exclude(category_id__in=wanted).delete()
    existing = set(
        OrganizationCategory.objects.filter(organization=organization).values_list('category_id', flat=True)
    )
    OrganizationCategory.objects.bulk_create([
        OrganizationCategory(organization=organization, category_id=cid) for cid in wanted if cid not in existing
    ])


def update_organization(actor, organization_id, **changes) -> Organization:
    """Modifie l'identité de l'organisation (`org.edit_profile` : propriétaire et administrateur seulement,
    jamais un éditeur ni un analyste, Q-CP3). Seules les clés présentes sont lues ; `logo=None` retire le logo.

    - `org_type` : refusé (400 `org_type_immutable`), le type ne change pas par l'API ;
    - le nom et la dénomination légale (`legal_name`) ne peuvent plus changer dès qu'une pièce de l'organisation est
      validée ou en attente d'examen, ou qu'une demande de changement de nom est ouverte (409
      `name_locked_by_verification` : passer par une demande de changement de nom, ADR 0011 D9) et le NIF dès qu'une pièce
      est validée (409 `nif_locked_by_verification`) : un compte vérifié ne se renomme pas sans nouvelle
      vérification (règle 3) ; un nom inchangé après normalisation n'est pas un renommage ; les pièces rattachées à une
      demande de nom ne comptent pas ; toute modification de nom écrit `OrganizationNameHistory(FREE_EDIT)` ;
    - l'autorisation est (re)faite sous verrou, juste avant l'écriture (révocation ou suspension entre-temps) ;
    - audit synchrone `ORG_UPDATED` (noms de champs seulement, jamais les valeurs) et événement
      `identity.organization_updated` dans la même transaction ; rien n'est écrit si rien ne change."""
    if 'org_type' in changes:
        raise serializers.ValidationError({'org_type': _error(
            "Le type d'une organisation ne peut pas être modifié.", 'org_type_immutable',
        )})
    unknown = set(changes) - set(UPDATABLE_FIELDS)
    if unknown:
        raise serializers.ValidationError({key: _error("Champ non modifiable.", 'read_only') for key in unknown})

    stored_new_logo = None
    try:
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            _authorize_member(actor, organization, 'org.edit_profile')

            errors = {}
            values = {}
            if 'name' in changes:
                values['name'] = _check_name(changes['name'], errors)
            if 'legal_name' in changes:
                values['legal_name'] = _check_legal_name(changes['legal_name'], errors)
            if 'description' in changes:
                values['description'] = _check_description(changes['description'], errors)
            if 'nif' in changes:
                values['nif'] = _check_nif(changes['nif'], errors)
            if 'category_ids' in changes:
                values['category_ids'] = _check_categories(changes['category_ids'], errors)
            if 'city_id' in changes or 'commune_id' in changes:
                city_id = changes['city_id'] if 'city_id' in changes else organization.city_id
                commune_id = changes['commune_id'] if 'commune_id' in changes else organization.commune_id
                if city_id is None and 'commune_id' not in changes:
                    commune_id = None  # retirer la ville retire aussi la commune (cohérence)
                _check_location(city_id, commune_id, errors)
                values['city_id'], values['commune_id'] = city_id, commune_id
            if changes.get('logo') is not None:
                _check_logo(changes['logo'], errors)
            if errors:
                raise serializers.ValidationError(errors)

            pieces = KycDocument.objects.filter(KycDocument.counting_q(), organization=organization)
            name_changes = (
                values.get('name') is not None and values['name'] != organization.name,
                values.get('legal_name') is not None and values['legal_name'] != organization.legal_name,
            )
            if any(name_changes) and name_is_locked(organization):
                raise OrganizationError(NAME_LOCKED_MESSAGE, 'name_locked_by_verification')
            if values.get('nif') is not None and values['nif'] != organization.nif and pieces.filter(
                    status=KycDocument.STATUS_VALIDE).exists():
                raise OrganizationError(
                    "Le NIF ne peut plus être modifié : une pièce de l'organisation est validée. "
                    "Contactez le support pour un changement.",
                    'nif_locked_by_verification',
                )

            touched = []
            old_names = (organization.name, organization.legal_name)
            for field in ('name', 'legal_name', 'description', 'nif', 'city_id', 'commune_id'):
                if field in values and values[field] != getattr(organization, field):
                    setattr(organization, field, values[field])
                    touched.append(field)
            old_logo_name = organization.logo.name if organization.logo else None
            if 'logo' in changes and (changes['logo'] is not None or old_logo_name):
                organization.logo = changes['logo']
                touched.append('logo')
            if touched:
                _save_with_logo_check(organization, update_fields=touched + ['updated_at'])
                if 'logo' in touched and organization.logo:
                    stored_new_logo = organization.logo.name
            if 'category_ids' in values:
                current = set(OrganizationCategory.objects.filter(
                    organization=organization).values_list('category_id', flat=True))
                if current != set(values['category_ids']):
                    from .governance import raise_assurance_level_from_categories

                    # Niveau d'assurance (ADR 0010 D6, correction S4) : le niveau effectif ACTUEL est d'abord persisté
                    # (retirer une catégorie sensible ne fait jamais sortir de la vérification renforcée), puis celui
                    # des nouvelles catégories ; seul le personnel Vérification l'abaisse.
                    raise_assurance_level_from_categories(organization)
                    _set_categories(organization, values['category_ids'])
                    touched.append('category_ids')
                    raise_assurance_level_from_categories(organization)
            if not touched:
                return organization
            if 'name' in touched or 'legal_name' in touched:
                # Anti-usurpation (Q1) : toute modification d'un nom écrit l'historique ; les valeurs n'y sont lisibles que
                # du personnel, jamais dans l'audit.
                record_name_history(
                    organization, OrganizationNameHistory.FREE_EDIT, old_names[0], organization.name, old_names[1],
                    organization.legal_name, actor,
                )
                record_audit(
                    actor, 'ORG_NAME_CHANGED', target=organization,
                    details=f"organization={organization.pk}; change_type={OrganizationNameHistory.FREE_EDIT}",
                    context=(CONTEXT_ORGANIZATION, organization.pk),
                )
            record_audit(
                actor, 'ORG_UPDATED', target=organization,
                details=f"organization={organization.pk}; fields={','.join(touched)}",
                context=(CONTEXT_ORGANIZATION, organization.pk),
            )
            publish_event(
                'identity.organization_updated', aggregate_type='organization', aggregate_id=organization.pk,
                payload={
                    'organization_id': str(organization.pk), 'fields': list(touched), 'actor_id': str(actor.pk),
                },
            )
            if 'logo' in touched and old_logo_name:
                storage = organization.logo.storage
                transaction.on_commit(lambda: _discard_stored_file(old_logo_name, storage))
    except BaseException:
        if stored_new_logo:
            _discard_stored_file(stored_new_logo, Organization._meta.get_field('logo').storage)
        raise
    return organization


def get_organization_for_member(actor, organization_id, capability='org.view_internal'):
    """Lecture réservée aux membres : `(organisation, rôle)`. Ordre des contrôles : non-membre
    (`DENY_RELATION`, aussi pour une organisation inexistante : pas d'oracle), état de l'organisation
    (suspendue `DENY_SECURITY`, archivée `DENY_OBJECT_STATE`), état du compte, puis capacité."""
    try:
        organization = Organization.objects.get(pk=organization_id)
    except (Organization.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        raise ContextDenied(DENY_RELATION, "Vous n'êtes pas membre de cette organisation.")
    membership = _authorize_member(actor, organization, capability)
    return organization, membership.role


def _ensure_creation_review_permission(actor):
    """Groupe « Vérification » (ADR 0010 D8, séparation des fonctions) : un superutilisateur n'a aucune exception."""
    from .governance import has_verification_permission

    if not has_verification_permission(actor, REVIEW_CREATION_PERMISSION):
        raise ContextDenied(DENY_PERMISSION, "Vous n'avez pas le droit de lever la revue de création.")


def clear_organization_creation_review(actor, organization_id) -> Organization:
    """Levée de la revue de création par le personnel (permission `identity.review_organization_creation`, ADR 0010
    §6.4) : `PENDING -> CLEARED` par mise à jour conditionnelle sous verrou (une seule levée gagne), audit
    `ORG_CREATION_REVIEW_CLEARED`, événements de gouvernance (`creation_review_cleared`) et de visibilité (les offres de
    l'organisation redeviennent publiques si elle l'est). Le refus d'une organisation douteuse passe par une restriction
    (`restrictions.impose_restriction`). Conflit d'intérêts : un acteur qui est ou a été membre de
    l'organisation, qui l'a créée, ou qui attend la confirmation d'une invitation Administrateur sur elle, ne lève pas
    sa revue (refus journalisé). Organisation sans revue en cours :
    409 `invalid_status`."""
    _ensure_creation_review_permission(actor)
    parsed = parse_uuid(organization_id)
    known = Organization.objects.filter(pk=parsed).first() if parsed is not None else None
    if known is not None and (
        known.created_by_id == actor.pk
        or Membership.objects.filter(organization=known, user_id=actor.pk).exists()
        # Personne entrée par une invitation Administrateur en attente de confirmation (correction S5).
        or OrganizationInvitation.objects.filter(
            organization=known, accepted_by_id=actor.pk,
            status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION,
        ).exists()
    ):
        record_audit(
            actor, 'ORG_CREATION_REVIEW_DENIED', target=known, details="reason=interest_conflict",
            context=(CONTEXT_ORGANIZATION, known.pk),
        )
        raise OrganizationError(
            "Vous ne pouvez pas lever la revue d'une organisation dont vous êtes ou avez été membre, "
            "ou que vous avez créée.",
            'interest_conflict', status.HTTP_403_FORBIDDEN,
        )
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        cleared = Organization.objects.filter(
            pk=organization.pk, creation_review_status=Organization.CREATION_REVIEW_PENDING,
        ).update(creation_review_status=Organization.CREATION_REVIEW_CLEARED, updated_at=timezone.now())
        if not cleared:
            raise OrganizationError("Cette organisation n'est pas en revue de création.", 'invalid_status')
        organization.refresh_from_db()
        record_audit(
            actor, 'ORG_CREATION_REVIEW_CLEARED', target=organization, details=f"lifecycle={organization.lifecycle_status}",
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        _publish_governance_change(organization, GOVERNANCE_CREATION_REVIEW_CLEARED, actor)
        _publish_status_change(organization, STATUS_REASON_CREATION_REVIEW_CLEARED, actor)
    return organization


def is_under_creation_review(organization) -> bool:
    return organization.creation_review_status == Organization.CREATION_REVIEW_PENDING


def _publish_governance_change(organization, change, actor):
    """`identity.organization_governance_changed` (ADR 0010 §7) : UUID et codes seulement."""
    publish_event(
        'identity.organization_governance_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'organization_id': str(organization.pk), 'change': change,
            'actor_id': str(actor.pk) if actor is not None else None,
        },
    )


def _publish_status_change(organization, reason, actor, extra=None):
    """`identity.seller_context_status_changed` ; `extra` : clés additives de la charge utile (codes seulement)."""
    publish_event(
        'identity.seller_context_status_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'context_type': CONTEXT_ORGANIZATION, 'context_id': str(organization.pk), 'reason': reason,
            'actor_id': str(actor.pk) if actor is not None else None, **(extra or {}),
        },
        deliver_now=True,  # visibilité des offres du vendeur à jour dès la fin de l'action (ADR 0006, A7)
    )


# --- Quota de membres d'équipe (ECA-03 Q3 ; ADR 0012, D1 à D7) --------------------------------------------------
# Ce qui est compté : appartenances `ACTIVE` de l'organisation, propriétaire compris (`count_active_members`). Les
# invitations en attente ne comptent pas. Seule une NOUVELLE appartenance (création ou réactivation) est soumise au
# quota : changement de rôle, transfert, départ, retrait et révocation ne le sont jamais (D4 : rien n'est retiré).

CAP_TEAM_MEMBER = 'CAP-TEAM-MEMBER'
# Refus neutre de l'invité (plan ECA-03 §4.2, §10) : ni limite, ni usage, ni nom de plan dans la réponse.
TEAM_FULL_MESSAGE = (
    "Cette équipe ne peut pas accueillir de nouveau membre pour le moment. Contactez l'organisation."
)
# Raison du refus de l'invité dans l'audit `INVITATION_REFUSED` (visible des gestionnaires : contexte organisation).
REFUSAL_TEAM_QUOTA = 'team_quota'
AUDIT_LIMIT_REACHED = 'ENTITLEMENT_LIMIT_REACHED'


def team_full_error():
    """409 `team_full` : l'invité qui accepte n'a pas le droit de voir le plan de l'organisation, il ne reçoit jamais
    le corps chiffré de `EntitlementDenied` (contrat de `platform_core.quotas`, point 7)."""
    return OrganizationError(TEAM_FULL_MESSAGE, 'team_full')


def ensure_team_room(organization):
    """Quota `CAP-TEAM-MEMBER` pour UNE appartenance de plus : lève `EntitlementDenied` (403 `DENY_ENTITLEMENT`, corps
    complet) si l'organisation est pleine. APRÈS l'autorisation et sous le verrou de l'organisation déjà posé par
    l'appelant (`_lock_organization`) : `used` est compté dans la transaction qui écrit (ADR 0012, D3)."""
    quotas.ensure_room(
        CONTEXT_ORGANIZATION, organization.pk, CAP_TEAM_MEMBER, used=count_active_members(organization.pk), adding=1,
    )


def team_has_room(organization) -> bool:
    """Même calcul qu'`ensure_team_room`, sans lever ni exposer de chiffres (refus neutre de l'invité)."""
    return quotas.has_room(
        CONTEXT_ORGANIZATION, organization.pk, CAP_TEAM_MEMBER, used=count_active_members(organization.pk), adding=1,
    )


def record_limit_reached(actor, organization_id, denial, operation):
    """Journalise `ENTITLEMENT_LIMIT_REACHED` (plan ECA-03 §7) HORS de la transaction annulée par le refus. Contexte =
    l'organisation ; `details` = capacité, limite, usage et opération, jamais de donnée personnelle. Au plus une trace
    par (organisation, capacité) et par fenêtre (`claim_limit_reached_audit`) : insister ne remplit pas le journal.
    Aucune notification ni e-mail : la réponse d'API suffit (plan ECA-03 §7)."""
    entitlement = denial.extra.get('entitlement') or {}
    capability = entitlement.get('capability')
    holder_id = parse_uuid(organization_id)
    if holder_id is None or not quotas.claim_limit_reached_audit(CONTEXT_ORGANIZATION, holder_id, capability):
        return
    record_audit(
        actor, AUDIT_LIMIT_REACHED, details=(
            f"capability={capability}; limit={entitlement.get('limit')}; used={entitlement.get('used')}; "
            f"operation={operation}"
        ), context=(CONTEXT_ORGANIZATION, holder_id),
    )


@contextmanager
def journal_limit_reached(actor, organization_id, operation):
    """À placer AUTOUR du `transaction.atomic()` d'une opération de gestionnaire (jamais à l'intérieur) : le refus de
    quota sort d'abord du bloc (tout est annulé), puis il est journalisé, puis relevé tel quel."""
    try:
        yield
    except quotas.EntitlementDenied as denial:
        record_limit_reached(actor, organization_id, denial, operation)
        raise


# --- Équipe -------------------------------------------------------------------------------

def _activate_membership(
    actor, organization, target, role, added_by=None, via=None, invited_by=None, scope=None, confirmed=False,
):
    """Noyau interne, JAMAIS exposé : crée l'appartenance `ACTIVE` ou réactive la même ligne (R12), puis audit
    `MEMBERSHIP_ADDED` (acteur = `actor`) et événement `identity.membership_changed` (acteur = `added_by`, par défaut
    `actor`). Aucune autorisation ici : l'appelant l'a faite sous verrou. Déjà membre actif : 409 `already_member`.
    `via='invitation'` et `invited_by` tracent l'origine dans l'audit et l'événement (ADR 0008 §5.1, §6). `scope` :
    périmètre de l'appartenance (défaut : organisation entière ; une réactivation repart du périmètre donné).
    `confirmed` : entrée après confirmation d'une invitation Administrateur (marqueur de l'événement).

    Point UNIQUE d'accroissement de l'équipe (ECA-03 Q3) : quota `CAP-TEAM-MEMBER` vérifié avant toute écriture, sous
    le verrou de l'organisation de l'appelant ; un ancien membre réactivé compte comme un nouveau. À la limite :
    `EntitlementDenied` (403), qui annule la transaction de l'appelant."""
    added_by = added_by or actor
    scope = scope or capabilities.ORGANIZATION_SCOPE
    membership = Membership.objects.filter(organization=organization, user=target).first()
    if membership is not None and membership.status == Membership.STATUS_ACTIVE:
        raise OrganizationError("Ce compte est déjà membre de l'organisation.", 'already_member')
    ensure_team_room(organization)
    now = timezone.now()
    if membership is None:
        membership = Membership.objects.create(
            organization=organization, user=target, role=role, status=Membership.STATUS_ACTIVE,
            scope_type=scope.type, scope_id=scope.id, added_by=added_by, joined_at=now,
        )
        change = CHANGE_ADDED
    else:
        membership.role, membership.status = role, Membership.STATUS_ACTIVE
        membership.scope_type, membership.scope_id = scope.type, scope.id
        membership.end_reason, membership.ended_at, membership.ended_by = '', None, None
        membership.added_by, membership.joined_at = added_by, now
        membership.save()
        change = CHANGE_REACTIVATED
    extra = f"via={via}; invited_by={invited_by}" if via else ''
    _audit_membership(actor, 'MEMBERSHIP_ADDED', organization, membership, None, role, extra=extra)
    _publish_membership_change(organization, membership, change, None, role, added_by, via=via, confirmed=confirmed)
    return membership


def add_member(actor, organization_id, user_id, role) -> Membership:
    """Ajoute (ou réactive) un membre actif. `org.manage_members` ; personne n'attribue OWNER par cette voie (400
    `use_primary_admin_nomination`, ADR 0010 D5 ; un administrateur reçoit d'abord 403) ni un rôle supérieur au sien
    (R10). Réactive la même ligne pour un ancien membre (R12). Un refus au plafond technique est journalisé hors
    transaction (file du personnel).

    NON EXPOSABLE : cet ajout direct se fait sans le consentement de la cible. Aucun endpoint n'appelle cette
    fonction (ADR 0008 : l'entrée dans une équipe passe par une invitation acceptée par la cible, voir
    `invitations.accept_invitation`) ; un test de garde de routes vérifie qu'aucune vue ne l'importe. Elle ne
    subsiste que pour les tests et les usages internes. Les refus portant sur la cible (inconnue, inactive,
    restreinte, au plafond) partagent une réponse unique et neutre. Équipe pleine (quota `CAP-TEAM-MEMBER`, après
    tous les contrôles d'autorisation) : 403 `DENY_ENTITLEMENT`, journalisé hors transaction."""
    _validate_role(role)
    capped = None
    try:
        with journal_limit_reached(actor, organization_id, 'add_member'), transaction.atomic():
            organization = _lock_organization(organization_id)
            actor_membership = _authorize_member(actor, organization, 'org.manage_members')
            if not capabilities.can_delegate(
                actor_membership.role, membership_scope(actor_membership), role, capabilities.ORGANIZATION_SCOPE,
            ):
                raise ContextDenied(DENY_PERMISSION, "Vous ne pouvez pas attribuer ce rôle.")
            if role == ROLE_OWNER:
                raise use_primary_admin_nomination_error()
            # La cible est verrouillée et son plafond vérifié avant toute lecture de ses appartenances.
            target = User.objects.select_for_update().filter(pk=user_id, is_active=True).first()
            if target is None or moderation_services.is_user_restricted(target.pk):
                raise _unavailable_user_error()
            try:
                _ensure_under_hard_limit(target.pk)
            except OrganizationError as error:
                capped = (target, getattr(error, 'account_review_reason', ACCOUNT_REVIEW_HARD_LIMIT))
                raise _unavailable_user_error()
            return _activate_membership(actor, organization, target, role)
    finally:
        if capped is not None:
            # Hors transaction (sinon la trace serait annulée avec le refus) : file du personnel (report B8, S5).
            record_account_review_refusal(*capped)


# --- Invitations : trace et balayage (le cycle de vie complet est dans `invitations.py`) ------------------------

def _audit_invitation(actor, action, organization, invitation, **extra):
    """Trace d'une invitation : UUID et codes seulement (jamais jeton, étiquette, nom, téléphone, e-mail)."""
    details = f"organization={organization.pk}; role={invitation.role}"
    for key, value in extra.items():
        details += f"; {key}={value}"
    record_audit(
        actor, action, target=invitation, details=details, context=(CONTEXT_ORGANIZATION, organization.pk),
    )


# Types de changement portés par `identity.organization_invitation_changed` qui ajoutent `accepted_by_id`
# (ADR 0010 §7).
INVITATION_CHANGES_WITH_ACCEPTED_BY = ('awaiting_confirmation', 'confirmed', 'rejected')
INVITATION_CHANGE_REJECTED = 'rejected'
# Raisons de rejet automatique d'une attente de confirmation (audit `INVITATION_REJECTED`, `reason=`).
REJECT_REASON_AUTHORITY_LOST = 'authority_lost'


def publish_invitation_change(organization, invitation, change, actor, accepted_by_id=None):
    """Événement `identity.organization_invitation_changed` (v1) : UUID et codes seulement (jamais nom, téléphone,
    indice, jeton, code de rattachement ni étiquette)."""
    payload = {
        'organization_id': str(organization.pk), 'invitation_id': str(invitation.pk), 'change': change,
        'role': invitation.role, 'actor_id': str(actor.pk) if actor is not None else None,
        'inviter_id': str(invitation.created_by_id) if invitation.created_by_id else None,
    }
    if change in INVITATION_CHANGES_WITH_ACCEPTED_BY:
        payload['accepted_by_id'] = str(accepted_by_id) if accepted_by_id else None
    publish_event(
        'identity.organization_invitation_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload=payload,
    )


def reject_awaiting_invitations_of_inviter(actor, organization, inviter_id, reason=REJECT_REASON_AUTHORITY_LOST):
    """Rejette (`AWAITING_CONFIRMATION -> REJECTED`, conditionnel) les attentes de confirmation créées par un émetteur
    retiré de l'organisation ou sanctionné (décision S3, L1-01-B7) : la personne qui a accepté son lien ne doit pas
    pouvoir entrer sur la foi d'un émetteur écarté. Dans la transaction de l'appelant, organisation verrouillée.
    Une trace `INVITATION_REJECTED` (`reason=`) et un événement `rejected` (la personne est prévenue, sans nom) par
    invitation. Une simple rétrogradation n'appelle pas cette fonction (un administrateur principal peut toujours
    confirmer). Seules les attentes VIVANTES sont rejetées : une attente échue reste au cron (`EXPIRED`). Renvoie le
    nombre d'attentes rejetées."""
    now = timezone.now()
    rejected = 0
    live = {
        'status': OrganizationInvitation.STATUS_AWAITING_CONFIRMATION, 'confirmation_expires_at__gt': now,
    }
    for invitation in OrganizationInvitation.objects.filter(
        organization=organization, created_by_id=inviter_id, **live,
    ).only('id', 'role', 'created_by', 'accepted_by'):
        done = OrganizationInvitation.objects.filter(pk=invitation.pk, **live).update(
            status=OrganizationInvitation.STATUS_REJECTED, closed_at=now, closed_by=actor, confirmed_by=actor,
            confirmation_code_hash='', updated_at=now,
        )
        if done:
            rejected += 1
            _audit_invitation(
                actor, 'INVITATION_REJECTED', organization, invitation, accepted_by=invitation.accepted_by_id,
                reason=reason,
            )
            publish_invitation_change(
                organization, invitation, INVITATION_CHANGE_REJECTED, actor, accepted_by_id=invitation.accepted_by_id,
            )
    return rejected


def reject_awaiting_invitations_of_account(user_id, actor=None, reason=REJECT_REASON_AUTHORITY_LOST) -> int:
    """Compte désactivé ou sanctionné (appelé par `sellers.set_account_active`, APRÈS sa transaction) : rejette ses
    attentes de confirmation dans chaque organisation, une transaction par organisation, verrou d'organisation en
    premier (ordre unique de l'ADR 0010 §11)."""
    total = 0
    organization_ids = set(OrganizationInvitation.objects.filter(
        created_by_id=user_id, status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION,
        confirmation_expires_at__gt=timezone.now(),
    ).values_list('organization_id', flat=True))
    for organization_id in sorted(organization_ids, key=str):
        with transaction.atomic():
            try:
                organization = _lock_organization(organization_id)
            except ContextDenied:
                continue
            total += reject_awaiting_invitations_of_inviter(actor, organization, user_id, reason)
    return total


def reject_awaiting_invitations_of_unavailable_inviters() -> int:
    """Filet du cron (`expire_invitations`, décision S3) : rejette (`authority_lost`, acteur nul) les attentes vivantes
    dont l'émetteur est inactif ou sous sanction bloquante, au cas où le chemin direct (`set_account_active`, admin
    Django) aurait été contourné (écriture en base, sanction échue puis reprise…). Deux requêtes de lecture, puis une
    transaction par couple (organisation, émetteur). Renvoie le nombre d'attentes rejetées."""
    now = timezone.now()
    pairs = set(OrganizationInvitation.objects.filter(
        status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION, confirmation_expires_at__gt=now,
        created_by__isnull=False,
    ).values_list('organization_id', 'created_by_id', 'created_by__is_active'))
    if not pairs:
        return 0
    restricted = moderation_services.get_restricted_user_ids({inviter for _, inviter, _ in pairs})
    total = 0
    for organization_id, inviter_id, is_active in sorted(pairs, key=lambda row: (str(row[0]), str(row[1]))):
        if is_active and inviter_id not in restricted:
            continue
        with transaction.atomic():
            try:
                organization = _lock_organization(organization_id)
            except ContextDenied:
                continue
            total += reject_awaiting_invitations_of_inviter(None, organization, inviter_id)
    return total


def sweep_invitations_of_inviter(actor, organization, inviter_id, new_role=None, new_scope=None):
    """Révoque (`authority_lost`) les invitations `PENDING` d'un inviteur qui perd son autorité : retiré ou parti
    (`new_role=None` : toutes), ou rétrogradé ou déplacé (`new_role`, `new_scope` : seules celles qu'il ne peut plus
    déléguer, `can_delegate` sur le rôle et le périmètre de l'invitation ; `new_scope=None` = organisation entière ;
    un périmètre partiel n'a plus `org.manage_members` au niveau de l'organisation). Dans la
    transaction de l'appelant ; mise à jour conditionnelle `PENDING -> REVOKED`, étiquette vidée, une trace par
    invitation, aucun événement. C'est du nettoyage : la garantie de sécurité reste la revérification de l'autorité
    à l'acceptation (ADR 0008 §5.1). Renvoie le nombre d'invitations révoquées."""
    now = timezone.now()
    revoked = 0
    inviter_scope = new_scope or capabilities.ORGANIZATION_SCOPE
    for invitation in OrganizationInvitation.objects.filter(
        organization=organization, created_by_id=inviter_id, status=OrganizationInvitation.STATUS_PENDING,
    ).only('id', 'role', 'scope_type', 'scope_id'):
        if (
            new_role is not None and capabilities.role_has_capability(new_role, 'org.manage_members')
            and capabilities.scope_allows(inviter_scope, 'org.manage_members')
            and capabilities.can_delegate(new_role, inviter_scope, invitation.role, membership_scope(invitation))
        ):
            continue
        done = OrganizationInvitation.objects.filter(
            pk=invitation.pk, status=OrganizationInvitation.STATUS_PENDING,
        ).update(
            status=OrganizationInvitation.STATUS_REVOKED, closed_at=now, closed_by=actor, label='', updated_at=now,
        )
        if done:
            revoked += 1
            _audit_invitation(actor, 'INVITATION_REVOKED', organization, invitation, reason='authority_lost')
    return revoked


def _publish_owners_changed(organization, actor):
    """Un siège de propriétaire a bougé : la visibilité publique dépend des propriétaires EFFECTIFS (ADR 0008 §6)."""
    _publish_status_change(organization, STATUS_REASON_OWNERS_CHANGED, actor)


def _effective_owners_before(organization, old_role):
    """Nombre de propriétaires effectifs AVANT une opération qui retire un siège de propriétaire. Sans objet
    (0) si l'organisation n'est pas active : la règle `last_effective_owner` ne la concerne pas."""
    if old_role != ROLE_OWNER or not is_organization_operational(organization):
        return 0
    return count_effective_owners(organization.pk)


def _ensure_not_orphaned(organization, effective_before) -> bool:
    """Règle `last_effective_owner` (ADR 0008 §9), appelée APRÈS l'écriture et sous verrou. Refuse (409) si
    l'organisation active n'a plus aucun propriétaire effectif à cause de l'opération (il y en avait un avant)
    ET a au moins une offre active. Sans offre active, l'opération est permise : renvoie vrai (organisation
    devenue orpheline, tracé `orphaned=true`). Lecture des offres par `marketplace.services` (import local :
    `marketplace` importe `identity.services`)."""
    if not is_organization_operational(organization) or effective_before < 1:
        return False
    if count_effective_owners(organization.pk) > 0:
        return False
    from apps.marketplace import services as marketplace_services
    if marketplace_services.seller_has_active_offers(CONTEXT_ORGANIZATION, organization.pk):
        raise _last_effective_owner_error()
    return True


def _apply_role_change(
    actor, organization, membership, new_role, audit_action='MEMBERSHIP_ROLE_CHANGED', reauth=False,
    publish_owners=True, new_scope=None, via=None, extra='',
):
    """Écrit un changement de rôle (verrou déjà posé, autorisation déjà faite) et vérifie les invariants
    après l'écriture : `last_owner` (zéro propriétaire) puis `last_effective_owner` (ADR 0008 §9) ; une
    transition qui les viole annule la transaction. Un mouvement de propriétaire publie `owners_changed`.
    `new_scope` : nouveau périmètre (None : inchangé) ; un administrateur principal couvre toujours toute
    l'organisation (forcé ici, et garanti en base par `membership_owner_org_scope`). `via='nomination'` : changement
    appliqué par une nomination (marqueur de l'événement : la notification de la nomination le couvre).
    Nominations (ADR 0010 §5.2, même transaction) : un changement de rôle de la cible invalide ses nominations
    ouvertes (`target_role_changed`, ou `superseded` si elle devient administrateur principal) ; un administrateur
    principal qui perd son siège voit invalider celles qu'il a lancées (`initiator_lost_authority`)."""
    old_role = membership.role
    old_scope = membership_scope(membership)
    scope = _target_scope(membership, new_role, new_scope)
    if old_role == new_role and scope == old_scope:
        return membership
    effective_before = _effective_owners_before(organization, old_role)
    Membership.objects.filter(pk=membership.pk, status=Membership.STATUS_ACTIVE).update(
        role=new_role, scope_type=scope.type, scope_id=scope.id, updated_at=timezone.now(),
    )
    membership.role = new_role
    membership.scope_type, membership.scope_id = scope.type, scope.id
    orphaned = False
    if old_role == ROLE_OWNER:
        if count_active_owners(organization.pk) < 1:
            raise _last_owner_error(organization)
        orphaned = _ensure_not_orphaned(organization, effective_before)
    _audit_membership(
        actor, audit_action, organization, membership, old_role, new_role, reauth, orphaned, old_scope=old_scope,
        extra=extra,
    )
    _publish_membership_change(organization, membership, CHANGE_ROLE_CHANGED, old_role, new_role, actor, via=via)
    if old_role != new_role:
        from . import governance

        governance.void_nominations_for_target(
            actor, organization, membership.user_id,
            governance.VOID_SUPERSEDED if new_role == ROLE_OWNER else governance.VOID_TARGET_ROLE_CHANGED,
        )
        if old_role == ROLE_OWNER:
            governance.void_nominations_by_initiator(actor, organization, membership.user_id)
    if capabilities.role_has_capability(old_role, 'org.manage_members'):
        # Il a pu inviter : ses invitations en attente sont revues dans la même transaction (ADR 0008 §5.1).
        sweep_invitations_of_inviter(actor, organization, membership.user_id, new_role=new_role, new_scope=scope)
    if old_role != new_role and ROLE_OWNER in (old_role, new_role):
        # Avant la publication de visibilité : la synchronisation des offres lit l'état de gouvernance.
        refresh_primary_admin_state(organization, actor)
    if publish_owners and ROLE_OWNER in (old_role, new_role):
        _publish_owners_changed(organization, actor)
    return membership


def change_member_role(actor, organization_id, user_id, new_role) -> Membership:
    """Change le rôle d'un membre actif (périmètre inchangé). `org.manage_roles` ; l'administrateur ne manipule que
    ADMIN, EDITOR, ANALYST et MEMBER (R9, R10) ; personne n'attribue OWNER par cette voie (400
    `use_primary_admin_nomination` : nomination, ADR 0010 D5) ; seul un administrateur principal retire OWNER, et
    jamais à un AUTRE administrateur principal d'une organisation à vérification renforcée (D7, 409) ; jamais zéro
    administrateur principal (R8). Délégation vérifiée sur le rôle et le périmètre (`can_delegate`). Interne
    (aucune route) : la route passe par `change_role`, qui exige en plus la ressaisie du mot de passe."""
    _validate_role(new_role)
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        actor_membership = _authorize_member(actor, organization, 'org.manage_roles')
        membership = _get_membership(organization, user_id)
        if membership.status != Membership.STATUS_ACTIVE:
            raise OrganizationError("Ce compte n'est pas membre de l'organisation.", 'member_not_found', 404)
        if not (_can_manage_member(actor_membership, membership) and capabilities.can_delegate(
            actor_membership.role, membership_scope(actor_membership), new_role, membership_scope(membership),
        )):
            raise ContextDenied(DENY_PERMISSION, "Vous ne pouvez pas modifier ce rôle.")
        if new_role == ROLE_OWNER:
            raise use_primary_admin_nomination_error()
        _ensure_primary_admin_change_allowed(actor, organization, membership)
        _ensure_target_available(membership.user_id)
        return _apply_role_change(actor, organization, membership, new_role)


def _end_membership(actor, organization, membership, end_reason, audit_action):
    """Passe l'appartenance à REVOKED (mise à jour conditionnelle) et vérifie après coup `last_owner` puis
    `last_effective_owner` (ADR 0008 §9)."""
    old_role = membership.role
    effective_before = _effective_owners_before(organization, old_role)
    now = timezone.now()
    done = Membership.objects.filter(pk=membership.pk, status=Membership.STATUS_ACTIVE).update(
        status=Membership.STATUS_REVOKED, end_reason=end_reason, ended_at=now, ended_by=actor, updated_at=now,
    )
    if not done:
        raise OrganizationError("Ce compte n'est pas membre de l'organisation.", 'member_not_found', 404)
    orphaned = False
    if old_role == ROLE_OWNER:
        # Une organisation archivée n'a plus de vie active : son dernier propriétaire peut la quitter (tracé).
        if organization.lifecycle_status != capabilities.LIFECYCLE_ARCHIVED and count_active_owners(organization.pk) < 1:
            raise _last_owner_error(organization)
        orphaned = _ensure_not_orphaned(organization, effective_before)
    membership.status, membership.end_reason, membership.ended_at = Membership.STATUS_REVOKED, end_reason, now
    _audit_membership(actor, audit_action, organization, membership, old_role, None, orphaned=orphaned)
    _publish_membership_change(organization, membership, CHANGE_REVOKED, old_role, None, actor)
    if capabilities.role_has_capability(old_role, 'org.manage_members'):
        # Retiré ou parti : ses invitations en attente sont révoquées dans la même transaction (ADR 0008 §5.1).
        sweep_invitations_of_inviter(actor, organization, membership.user_id)
    from . import governance

    # La cible d'une nomination ouverte qui part n'est plus nommable ; un administrateur principal qui part n'est plus
    # l'initiateur habilité de ses nominations (ADR 0010 §5.2, même transaction).
    governance.void_nominations_for_target(actor, organization, membership.user_id, governance.VOID_TARGET_LEFT)
    if old_role == ROLE_OWNER:
        governance.void_nominations_by_initiator(actor, organization, membership.user_id)
    if end_reason == Membership.END_REMOVED:
        # Retiré (pas parti de lui-même), QUEL QUE SOIT son rôle actuel (un émetteur rétrogradé puis retiré garde des
        # attentes) : ses attentes de confirmation sont rejetées (décision S3, L1-01-B7).
        reject_awaiting_invitations_of_inviter(actor, organization, membership.user_id)
    if old_role == ROLE_OWNER:
        refresh_primary_admin_state(organization, actor)  # avant la publication de visibilité
        _publish_owners_changed(organization, actor)
    return membership


def revoke_member(actor, organization_id, user_id) -> Membership:
    """Retire un membre (`org.manage_members`). L'administrateur n'agit jamais sur un propriétaire (R9).
    Pour se retirer soi-même, utiliser `leave_organization`. Effet immédiat (R11)."""
    if str(user_id) == str(actor.pk):
        raise OrganizationError("Utilisez « quitter l'organisation ».", 'use_leave', status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        actor_membership = _authorize_member(actor, organization, 'org.manage_members')
        membership = _get_membership(organization, user_id)
        if membership.status != Membership.STATUS_ACTIVE:
            raise OrganizationError("Ce compte n'est pas membre de l'organisation.", 'member_not_found', 404)
        if not _can_manage_member(actor_membership, membership):
            raise ContextDenied(DENY_PERMISSION, "Vous ne pouvez pas retirer ce membre.")
        return _end_membership(actor, organization, membership, Membership.END_REMOVED, 'MEMBERSHIP_REVOKED')


def leave_organization(user, organization_id) -> Membership:
    """Sortie volontaire d'un membre (`org.leave`), refusée pour le dernier propriétaire. Autorisée aussi
    pour une organisation suspendue ou archivée (ADR 0006, amendement 1, Q-F4) : jamais bloquée."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        membership = _authorize_member(user, organization, 'org.leave')
        return _end_membership(user, organization, membership, Membership.END_LEFT, 'MEMBERSHIP_REVOKED')


# --- Équipe : opérations par `membership_id` (ADR 0008 §5.2, contrat d'API 1.x) ---------------------------------
# Elles résolvent le membre DANS l'organisation du chemin (autre organisation ou inexistant : 404 identique) et
# réutilisent les mêmes noyaux privés que les fonctions par `user_id` ci-dessus.

_ROLE_ORDER = Case(
    *[When(role=role, then=Value(rank)) for rank, role in enumerate(ROLES)], default=Value(len(ROLES)),
    output_field=IntegerField(),
)


@dataclass(frozen=True)
class TeamList:
    """Liste des membres actifs et ce qu'il faut pour la présenter sans requête par ligne."""

    queryset: object
    can_manage: bool  # l'appelant a `org.manage_members` : `is_last_effective_owner` lui est révélé
    sole_effective_owner_id: Optional[object]  # compte du seul propriétaire effectif (None si zéro, ou plusieurs)


def sole_effective_owner_id(organization_id):
    """Compte du seul propriétaire effectif de l'organisation, sinon None."""
    owners = _effective_owner_ids(organization_id)
    return next(iter(owners)) if len(owners) == 1 else None


def list_members(actor, organization_id) -> TeamList:
    """Membres ACTIFS (`org.view_internal`, tout rôle). Ordre : administrateurs principaux, administrateurs,
    éditeurs, analystes, membres, puis `joined_at`, puis identifiant. Seul `full_name` du compte est lu (abrégé à
    l'affichage)."""
    organization, role = get_organization_for_member(actor, organization_id, 'org.view_internal')
    queryset = Membership.objects.filter(
        organization=organization, status=Membership.STATUS_ACTIVE,
    ).select_related('user').only(
        'id', 'organization', 'user', 'role', 'scope_type', 'scope_id', 'status', 'joined_at', 'user__full_name',
    ).annotate(role_rank=_ROLE_ORDER).order_by('role_rank', 'joined_at', 'id')
    can_manage = capabilities.role_has_capability(role, 'org.manage_members')
    return TeamList(queryset, can_manage, sole_effective_owner_id(organization.pk) if can_manage else None)


def _get_organization(organization_id) -> Organization:
    """Organisation sans verrou ; inexistante = même refus qu'un non-membre."""
    try:
        return Organization.objects.get(pk=organization_id)
    except (Organization.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        raise ContextDenied(DENY_RELATION, "Vous n'êtes pas membre de cette organisation.")


def _get_member(organization, membership_id) -> Membership:
    """Appartenance ACTIVE de CETTE organisation (IDOR : une autre organisation répond comme l'inexistant)."""
    membership = Membership.objects.filter(
        pk=membership_id, organization=organization, status=Membership.STATUS_ACTIVE,
    ).select_related('user').first()
    if membership is None:
        raise OrganizationError("Ce membre est introuvable.", 'member_not_found', status.HTTP_404_NOT_FOUND)
    return membership


def _require_reauthentication(actor, organization, confirm, password, action):
    """Ressaisie du mot de passe (ADR 0008 §8.2) : `confirm` vrai ET `password` (400), puis vérification AVANT
    le verrou (le hachage est lent). Échec : 403 `reauthentication_failed`, compteur d'échecs par compte (429
    au-delà du seuil) et trace `ORG_SENSITIVE_REAUTH_FAILED` hors transaction. Le mot de passe n'est jamais
    journalisé. Pas de fenêtre de confiance."""
    if confirm is not True:
        raise OrganizationError(
            "Confirmez l'opération pour continuer.", 'confirmation_required', status.HTTP_400_BAD_REQUEST,
        )
    if not isinstance(password, str) or not password:
        raise OrganizationError(
            "Saisissez votre mot de passe pour confirmer.", 'password_required', status.HTTP_400_BAD_REQUEST,
        )
    key = str(actor.pk)
    REAUTH_FAILURES.acquire(key)  # atomique : la tentative est comptée avant la vérification
    if not actor.check_password(password):
        record_audit(
            actor, 'ORG_SENSITIVE_REAUTH_FAILED', target=organization,
            details=f"organization={organization.pk}; action={action}",
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        raise OrganizationError(
            "Mot de passe incorrect.", 'reauthentication_failed', status.HTTP_403_FORBIDDEN,
        )
    REAUTH_FAILURES.success(key)


def _target_scope(membership, new_role, new_scope) -> capabilities.Scope:
    """Périmètre résultant d'un changement de rôle : organisation entière pour OWNER ; sinon celui demandé ; sinon
    (champ absent) le périmètre actuel, inchangé (décision L1-01-B6, contrat §7.2)."""
    if new_role == ROLE_OWNER:
        return capabilities.ORGANIZATION_SCOPE
    return new_scope or membership_scope(membership)


def _resolve_role_change(actor, organization, membership_id, new_role, new_scope):
    """Acteur autorisé (`org.manage_roles`), cible de CETTE organisation, délégation permise sur le rôle et le
    périmètre actuels de la cible comme sur le rôle et le périmètre résultants (`can_delegate`, ADR 0010 §9.1)."""
    actor_membership = _authorize_member(actor, organization, 'org.manage_roles')
    membership = _get_member(organization, membership_id)
    actor_scope = membership_scope(actor_membership)
    target_scope = _target_scope(membership, new_role, new_scope)
    if not (_can_manage_member(actor_membership, membership)
            and capabilities.can_delegate(actor_membership.role, actor_scope, new_role, target_scope)):
        raise ContextDenied(DENY_PERMISSION, "Vous ne pouvez pas modifier ce rôle.")
    _ensure_target_available(membership.user_id)
    return membership


def _role_change_needs_reauth(membership, new_role) -> bool:
    """Seule la rétrogradation d'un administrateur principal (soi-même, ou un autre en organisation standard) exige la
    ressaisie : la promotion vers OWNER est refusée avant (nomination, ADR 0010 §9.2)."""
    return membership.role == ROLE_OWNER


def change_role(
    actor, organization_id, membership_id, new_role, confirm=False, password=None, scope=None,
) -> Membership:
    """Change le rôle d'un membre actif de l'organisation (`org.manage_roles`, contrat §7.2). L'administrateur ne
    touche jamais un administrateur principal. `role=OWNER` : 400 `use_primary_admin_nomination`, après les contrôles
    d'autorisation (un administrateur ou un éditeur reçoit toujours 403) et avant toute ressaisie : un administrateur
    principal se nomme par une nomination acceptée (ADR 0010 D5). Rétrogradation d'un administrateur principal :
    `confirm` et ressaisie du mot de passe ; celle d'un AUTRE administrateur principal est refusée en organisation à
    vérification renforcée (409 `primary_admin_change_requires_verification`, D7, avant la ressaisie). Invariants
    `last_owner` et `last_effective_owner` vérifiés sous verrou. Même rôle et même périmètre : aucun effet, aucune
    trace. `scope` (contrat §7.2) : périmètre visé ; absent ou nul, le périmètre actuel est conservé ; seul
    `ORGANIZATION` est accepté en V1 (sinon 400 `{"scope": [...]}`)."""
    _validate_role(new_role)
    new_scope = _validate_scope(scope)
    organization = _get_organization(organization_id)
    membership = _resolve_role_change(actor, organization, membership_id, new_role, new_scope)
    if new_role == ROLE_OWNER:
        raise use_primary_admin_nomination_error()
    if membership.role == new_role and membership_scope(membership) == _target_scope(membership, new_role, new_scope):
        return membership  # même rôle : ni ressaisie, ni quota, ni trace (l'autorisation a déjà été vérifiée)
    _ensure_primary_admin_change_allowed(actor, organization, membership)
    reauth = _role_change_needs_reauth(membership, new_role)
    if reauth:
        _require_reauthentication(actor, organization, confirm, password, REAUTH_DEMOTE_OWNER)
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        membership = _resolve_role_change(actor, organization, membership_id, new_role, new_scope)
        _ensure_primary_admin_change_allowed(actor, organization, membership)
        if _role_change_needs_reauth(membership, new_role) and not reauth:
            # Le rôle de la cible a changé entre la lecture et le verrou : la ressaisie n'a pas eu lieu.
            raise OrganizationError(
                "Mot de passe incorrect.", 'reauthentication_failed', status.HTTP_403_FORBIDDEN,
            )
        _apply_role_change(actor, organization, membership, new_role, reauth=reauth, new_scope=new_scope)
    return membership


def remove_member(actor, organization_id, membership_id) -> Membership:
    """Retire un membre (`org.manage_members`). Soi-même : 400 `use_leave`. Un administrateur principal ne se retire
    jamais directement (409 `owner_must_be_demoted` : le rétrograder d'abord, ce qui exige la ressaisie du mot de
    passe). Effet immédiat ; les invitations en attente créées par la personne retirée sont révoquées dans la même
    transaction (`sweep_invitations_of_inviter`)."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        actor_membership = _authorize_member(actor, organization, 'org.manage_members')
        membership = _get_member(organization, membership_id)
        if membership.user_id == actor.pk:
            raise OrganizationError("Utilisez « quitter l'organisation ».", 'use_leave', status.HTTP_400_BAD_REQUEST)
        if not _can_manage_member(actor_membership, membership):
            raise ContextDenied(DENY_PERMISSION, "Vous ne pouvez pas retirer ce membre.")
        if membership.role == ROLE_OWNER:
            raise OrganizationError(
                "Un administrateur principal ne peut pas être retiré directement : rétrogradez-le d'abord.",
                'owner_must_be_demoted',
            )
        return _end_membership(actor, organization, membership, Membership.END_REMOVED, 'MEMBERSHIP_REVOKED')


def assert_account_removable(user):
    """Refuse la suppression définitive d'un compte (point unique : `UserAdmin`, récepteur `pre_delete`) :
    - 409 `last_owner_account` : seul propriétaire ACTIF d'une organisation active OU suspendue (elle deviendrait
      orpheline) ;
    - 409 `blocking_sanction` : sanction bloquante en cours (on désactive le compte, l'historique de sanction ne
      doit pas disparaître) ;
    - 409 `open_grave_report` : signalement ouvert pour motif grave visant le compte, une de ses offres, un avis qu'il
      a reçu OU écrit, un message qu'il a envoyé, ou ceux de son profil prestataire (preuves à conserver jusqu'à la
      clôture).
    Ne bloque PAS la désactivation (`is_active`). Dette (ADR 0006, section 15) : chemin de secours audité du
    personnel et sort des organisations orphelines, à livrer avec L1-01 / la suppression de compte. Garde sans
    verrou (TOCTOU possible entre le contrôle et la suppression, voir ADR §20)."""
    blockers = account_removal_blockers(user)
    if blockers.organizations:
        raise OrganizationError(
            "Ce compte est le seul administrateur principal d'une organisation active ou suspendue : désignez "
            "d'abord un autre administrateur principal.",
            'last_owner_account',
        )
    if blockers.other_code == 'blocking_sanction':
        raise OrganizationError(
            "Ce compte fait l'objet d'une sanction en cours : désactivez-le plutôt que de le supprimer.",
            'blocking_sanction',
        )
    if blockers.other_code == 'open_grave_report':
        raise _open_report_error()


# `suggested_action` d'un blocage d'organisation (contrat d'API L1-01, section 3).
ACTION_TRANSFER_OWNERSHIP = 'transfer_ownership'
ACTION_ARCHIVE = 'archive'
ACTION_WAIT_FOR_UNSUSPENSION = 'wait_for_unsuspension'


@dataclass(frozen=True)
class OrganizationBlocker:
    organization_id: UUID
    name: str
    status: str
    other_members_count: int
    suggested_action: str


@dataclass(frozen=True)
class AccountRemovalBlockers:
    organizations: tuple
    other_code: Optional[str]  # None, 'blocking_sanction' ou 'open_grave_report' : jamais détaillé


def account_removal_blockers(user, limit=None) -> AccountRemovalBlockers:
    """Décision UNIQUE de suppression d'un compte (lue par `assert_account_removable` et par
    `GET me/account-deletion-blockers/`) : organisations non archivées dont le compte est le seul propriétaire actif
    (suspendues comprises ; `status` dérivé : `SUSPENDED` ou `ACTIVE`), puis premier blocage « autre » (sanction bloquante, puis signalement grave). `limit` ne borne que
    la liste renvoyée (affichage), jamais la décision. Comptage seulement des autres membres, aucune identité."""
    owned = Membership.objects.filter(
        user_id=user.pk, role=ROLE_OWNER, status=Membership.STATUS_ACTIVE,
    ).values('organization_id')
    sole = Organization.objects.filter(
        lifecycle_status__in=(
            capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT, capabilities.LIFECYCLE_CLOSING,
        ), pk__in=owned,
    ).annotate(
        owners=Count(
            'memberships', filter=Q(memberships__role=ROLE_OWNER, memberships__status=Membership.STATUS_ACTIVE),
        ),
        active_members=Count('memberships', filter=Q(memberships__status=Membership.STATUS_ACTIVE)),
    ).order_by(Lower('name'), 'pk')
    rows = []
    for organization in sole:
        if organization.owners > 1:
            continue
        others = max(organization.active_members - 1, 0)
        suspended = _is_suspended(organization)
        if suspended:
            action = ACTION_WAIT_FOR_UNSUSPENSION
        elif others > 0:
            action = ACTION_TRANSFER_OWNERSHIP
        else:
            action = ACTION_ARCHIVE
        rows.append(OrganizationBlocker(
            organization.pk, organization.name, 'SUSPENDED' if suspended else 'ACTIVE', others, action,
        ))
    other = None
    if moderation_services.is_user_restricted(user.pk):
        other = 'blocking_sanction'
    else:
        provider_id = ProviderProfile.objects.filter(user_id=user.pk).values_list('pk', flat=True).first()
        if (
            moderation_services.has_open_grave_report('user', [user.pk])
            or _context_has_grave_evidence(CONTEXT_USER, user.pk)
            or (provider_id is not None and _context_has_grave_evidence(CONTEXT_PROVIDER, provider_id))
            or _author_has_grave_evidence(user.pk)
        ):
            other = 'open_grave_report'
    return AccountRemovalBlockers(tuple(rows[:limit] if limit is not None else rows), other)


def assert_provider_removable(profile):
    """Refuse la suppression définitive d'un profil prestataire tant qu'un signalement ouvert pour motif grave vise
    une de ses offres ou un de ses avis reçus (409 `open_grave_report`). Il n'existe pas de signalement du profil
    lui-même : la cible « utilisateur » est contrôlée avec le compte."""
    if _context_has_grave_evidence(CONTEXT_PROVIDER, profile.pk):
        raise _open_report_error()


def _open_report_error():
    return OrganizationError(
        "Un signalement grave est en cours : la suppression est impossible tant qu'il n'est pas clos.",
        'open_grave_report',
    )


def _context_has_grave_evidence(context_type, context_id) -> bool:
    """Offres et avis reçus d'un contexte sous signalement grave ouvert. Imports locaux : `marketplace` et `reviews`
    importent `identity.services` (cycle) ; l'appel reste par leurs `services.py`."""
    from apps.marketplace import services as marketplace_services
    from apps.reviews import services as reviews_services
    return (
        marketplace_services.has_open_grave_report_on_seller(context_type, context_id)
        or reviews_services.has_open_grave_report_on_seller(context_type, context_id)
    )


def _author_has_grave_evidence(user_id) -> bool:
    """Avis écrits et messages envoyés par le compte sous signalement grave ouvert (ils partent avec lui par cascade
    de clé étrangère : preuves à conserver)."""
    from apps.messaging import services as messaging_services
    from apps.reviews import services as reviews_services
    return (
        reviews_services.has_open_grave_report_on_author(user_id)
        or messaging_services.has_open_grave_report_on_sender(user_id)
    )

"""Gouvernance des organisations : nomination d'un administrateur principal et niveau d'assurance (L1-01-B9 ; ADR 0010
D5, D6, D7, §4.4 à §4.6, §5.2, §6.3, §8 ; contrat d'API L1-01 §7.2 et §7.3).

Règles clés :
- un administrateur principal ne naît jamais d'un changement de rôle direct ni d'une invitation (Q21) : il faut une
  nomination créée par un administrateur principal EFFECTIF (ressaisie de son mot de passe), ACCEPTÉE par la personne
  proposée et, si l'organisation est à vérification renforcée, APPROUVÉE par l'équipe Vérification (personnel ni membre
  ni ancien membre de l'organisation, ni initiateur, ni cible). Aucun rôle ne change avant l'aboutissement ;
- toute mutation se fait sous `_lock_organization` (ordre unique : organisation, nomination, appartenances, comptes) ;
  les passages d'état sont des mises à jour conditionnelles (une seule de deux requêtes concurrentes gagne) ; les
  invariants « une nomination ouverte par cible » et « un remplacement ouvert par organisation » sont garantis ici,
  sous ce verrou (aucune unicité conditionnelle en base) ;
- toutes les conditions sont revérifiées au moment d'appliquer (cible toujours membre active, initiateur toujours
  administrateur principal effectif, organisation opérationnelle) ; une nomination devenue sans objet est INVALIDÉE
  (`VOID`, motif fermé), dans la transaction qui en est la cause quand c'est possible ;
- le niveau d'assurance (`assurance_level`) est interne : jamais public, jamais achetable, jamais un score (règles 2
  à 4). Il est fixé par le personnel Vérification (audité) ou relevé par une catégorie sensible (`HighAssuranceCategory`),
  et ne baisse jamais automatiquement ;
- audit synchrone (règle 12) et événement `identity.primary_admin_nomination_changed` dans la même transaction : UUID
  et codes seulement, jamais de nom, de téléphone, d'e-mail ni de mot de passe ;
- aucun service ne reçoit de plan, de prix ni d'entitlement (règle 2).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_OBJECT_STATE, DENY_PERMISSION, ContextDenied
from apps.common.utils import parse_uuid
from apps.moderation import services as moderation_services
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from . import capabilities
from .capabilities import ROLE_ADMIN, ROLE_ANALYST, ROLE_EDITOR, ROLE_MEMBER, ROLE_OWNER
from .models import (
    HighAssuranceCategory, Membership, Organization, OrganizationCategory, OrganizationInvitation,
    PrimaryAdminNomination, User,
)
from .organizations import (
    STATE_CAUSE_SYNC, OrganizationError, _apply_role_change, _authorize_member, _effective_owner_ids,
    _ensure_organization_usable, _ensure_target_available, _get_member, _get_organization, _lock_organization,
    _publish_owners_changed, _require_reauthentication, effective_owner_ids_by_organization, get_identity_settings,
    get_organization_for_member, is_organization_operational, membership_scope, refresh_primary_admin_state,
)


KIND_PROMOTE = PrimaryAdminNomination.KIND_PROMOTE
KIND_TRANSFER = PrimaryAdminNomination.KIND_TRANSFER
KINDS = (KIND_PROMOTE, KIND_TRANSFER)
# Rôle que l'initiateur d'un remplacement prend à l'aboutissement (jamais OWNER ; `MEMBER` gardé en dernier choix,
# Q-D2-3 : le contrat l'autorise).
TRANSFER_SELF_ROLES = (ROLE_ADMIN, ROLE_EDITOR, ROLE_ANALYST, ROLE_MEMBER)

OPEN_STATUSES = PrimaryAdminNomination.OPEN_STATUSES

# Motifs fermés d'une invalidation (ADR 0010 §4.4).
VOID_TARGET_LEFT = 'target_left'
VOID_TARGET_ROLE_CHANGED = 'target_role_changed'
VOID_TARGET_UNAVAILABLE = 'target_unavailable'
VOID_INITIATOR_LOST_AUTHORITY = 'initiator_lost_authority'
VOID_ORGANIZATION_UNAVAILABLE = 'organization_unavailable'
VOID_SUPERSEDED = 'superseded'

# Décision de l'équipe Vérification et motifs fermés (contrat §7.3.5) : jamais de texte libre.
DECISION_APPROVE = 'APPROVE'
DECISION_REJECT = 'REJECT'
DECISIONS = (DECISION_APPROVE, DECISION_REJECT)
REVIEW_REASONS = (
    'authority_confirmed', 'authority_not_established', 'documents_required', 'conflict_detected', 'other',
)

# Niveau d'assurance (ADR 0010 D6) : ordre croissant d'exigence ; motifs fermés d'un changement par le personnel.
ASSURANCE_LEVELS = (
    Organization.ASSURANCE_STANDARD, Organization.ASSURANCE_ENHANCED, Organization.ASSURANCE_PRE_VERIFICATION,
)
_ASSURANCE_RANK = {level: rank for rank, level in enumerate(ASSURANCE_LEVELS)}
ASSURANCE_REASONS = ('regulated_sector', 'public_entity', 'risk_signal', 'documents_reviewed', 'other')
ASSURANCE_REASON_CATEGORY = 'category'

REVIEW_NOMINATION_PERMISSION = 'identity.review_primaryadminnomination'
SET_ASSURANCE_PERMISSION = 'identity.set_assurance_level'

# Ressaisie (ADR 0010 §8, `ORG_SENSITIVE_REAUTH_FAILED`, `action=`).
REAUTH_NOMINATE_PRIMARY_ADMIN = 'nominate_primary_admin'

# Événement `identity.primary_admin_nomination_changed` (ADR 0010 §7) : valeurs de `change`.
EVENT_TYPE = 'identity.primary_admin_nomination_changed'
CHANGE_REQUESTED = 'requested'
CHANGE_REVIEW_REQUESTED = 'review_requested'
CHANGE_COMPLETED = 'completed'
CHANGE_DECLINED = 'declined'
CHANGE_CANCELLED = 'cancelled'
CHANGE_REJECTED = 'rejected'
CHANGE_EXPIRED = 'expired'
CHANGE_VOIDED = 'voided'

LIST_OPEN = 'open'
LIST_CLOSED = 'closed'

PURGE_BATCH_SIZE = 500
SYNC_BATCH_SIZE = 500


# --- Erreurs ---------------------------------------------------------------------------------------------------

def _not_found_error():
    """Inexistante, d'une autre organisation, ou ne visant pas l'appelant : réponse IDENTIQUE (aucun oracle)."""
    return OrganizationError("Cette nomination est introuvable.", 'nomination_not_found', status.HTTP_404_NOT_FOUND)


def _not_pending_error():
    return OrganizationError(
        "Cette nomination n'est plus en attente : elle a été décidée, annulée, a expiré ou n'est plus valable.",
        'nomination_not_pending',
    )


def _already_open_error():
    return OrganizationError(
        "Une nomination est déjà en cours pour cette personne, ou un remplacement est déjà en cours dans "
        "l'organisation.",
        'nomination_already_open',
    )


def _invalid_nomination_error(message):
    return OrganizationError(message, 'invalid_nomination', status.HTTP_400_BAD_REQUEST)


def _confirmation_required_error():
    return OrganizationError(
        "Confirmez l'opération pour continuer.", 'confirmation_required', status.HTTP_400_BAD_REQUEST,
    )


# --- Niveau d'assurance (ADR 0010 D6) ----------------------------------------------------------------------------

def _max_level(*levels) -> str:
    return max((level for level in levels if level in _ASSURANCE_RANK), key=_ASSURANCE_RANK.get,
               default=Organization.ASSURANCE_STANDARD)


def _category_level(organization_id) -> str:
    """Niveau exigé par les catégories de l'organisation listées dans `HighAssuranceCategory` (une requête)."""
    category_ids = OrganizationCategory.objects.filter(organization_id=organization_id).values('category_id')
    return _max_level(*HighAssuranceCategory.objects.filter(category_id__in=category_ids).values_list(
        'level', flat=True,
    ))


def assurance_level_effective(organization) -> str:
    """Niveau EFFECTIF : le plus exigeant entre le niveau stocké et celui des catégories sensibles de l'organisation
    (une catégorie ajoutée à la liste après coup s'applique donc sans attendre). Interne, jamais exposé."""
    return _max_level(organization.assurance_level, _category_level(organization.pk))


def requires_enhanced_verification(organization) -> bool:
    """Vrai si l'organisation est à vérification renforcée (`ENHANCED` ou `PRE_VERIFICATION`, niveau effectif) :
    revue des nominations par l'équipe Vérification (D5) et changement de rôle d'un autre administrateur principal
    refusé (D7)."""
    return assurance_level_effective(organization) != Organization.ASSURANCE_STANDARD


def _mark_open_nominations_for_review(organization):
    """Un niveau devenu renforcé s'applique aux nominations pas encore acceptées (ADR 0010 §6.3). Le drapeau ne passe
    que de faux à vrai : il n'est jamais abaissé."""
    PrimaryAdminNomination.objects.filter(
        organization=organization, status=PrimaryAdminNomination.STATUS_PENDING_ACCEPTANCE, requires_review=False,
    ).update(requires_review=True, updated_at=timezone.now())


def raise_assurance_level_from_categories(organization):
    """Persiste dans le niveau STOCKÉ le niveau exigé par les catégories sensibles ACTUELLES de l'organisation, sans
    jamais l'abaisser : appelée AVANT tout ce qui pourrait faire baisser le niveau effectif (retrait d'une catégorie
    par l'organisation, abaissement ou suppression d'une `HighAssuranceCategory`) et APRÈS tout ce qui peut le relever
    (ajout d'une catégorie, inscription d'une catégorie sensible). Ainsi le niveau effectif ne baisse que par
    `set_organization_assurance_level` (correction S4). Dans la transaction de l'appelant, organisation verrouillée.
    Audit `ORG_ASSURANCE_LEVEL_CHANGED` (système, `reason=category`). Renvoie vrai si le niveau a été relevé."""
    wanted = _category_level(organization.pk)
    old = organization.assurance_level
    if _ASSURANCE_RANK[wanted] <= _ASSURANCE_RANK.get(old, 0):
        return False
    Organization.objects.filter(pk=organization.pk).update(assurance_level=wanted, updated_at=timezone.now())
    organization.assurance_level = wanted
    record_audit(
        None, 'ORG_ASSURANCE_LEVEL_CHANGED', target=organization,
        details=f"old={old}; new={wanted}; reason={ASSURANCE_REASON_CATEGORY}",
        context=(CONTEXT_ORGANIZATION, organization.pk),
    )
    _mark_open_nominations_for_review(organization)
    return True


def persist_category_assurance_levels(category_id) -> int:
    """Pour chaque organisation qui porte la catégorie : persiste le niveau effectif dans le niveau stocké
    (`raise_assurance_level_from_categories`), un bloc atomique par organisation, verrou d'organisation en premier (ces
    blocs ne sont que des points de sauvegarde quand l'appelant a déjà ouvert une transaction : services et signaux des
    catégories sensibles).
    Appelée par le service des catégories sensibles AVANT un abaissement, un changement de catégorie ou une suppression
    (le niveau acquis est conservé) et APRÈS une inscription ou un relèvement (les organisations concernées entrent en
    vérification renforcée, y compris leurs nominations pas encore acceptées). Renvoie le nombre d'organisations
    relevées. Idempotente."""
    raised = 0
    organization_ids = set(OrganizationCategory.objects.filter(category_id=category_id).values_list(
        'organization_id', flat=True,
    ))
    for organization_id in sorted(organization_ids, key=str):
        with transaction.atomic():
            try:
                organization = _lock_organization(organization_id)
            except ContextDenied:
                continue
            raised += raise_assurance_level_from_categories(organization)
    return raised


def persist_all_category_assurance_levels() -> int:
    """Rattrapage idempotent de toutes les catégories sensibles inscrites (commande `persist_assurance_levels` ; aucune
    migration de données ne l'appelle). Un bloc atomique par organisation, simple point de sauvegarde si l'appelant est
    déjà en transaction."""
    return sum(
        persist_category_assurance_levels(category_id)
        for category_id in HighAssuranceCategory.objects.values_list('category_id', flat=True)
    )


# --- Catégories sensibles : service unique (inscrire, modifier, supprimer ; correction S4) -------------------------
# Toute écriture passe par les trois crochets ci-dessous, qu'elle vienne de l'admin (`save_high_assurance_category`,
# `delete_high_assurance_category`) ou de l'ORM direct (signaux de `signals.py` pour `save` et `delete`, queryset du
# modèle pour `update`). `bulk_create` n'émet rien : une insertion ne peut que relever le niveau effectif, persisté
# avant tout retrait ; `update_conflicts=True` (réécriture) est refusé par le queryset. Le SQL brut n'est pas couvert
# (interdit par le projet).

def save_high_assurance_category(actor, row) -> HighAssuranceCategory:
    """Inscrit ou modifie une catégorie sensible au nom de `actor` (journalisé)."""
    row._audit_actor = actor
    with transaction.atomic():
        row.save()
    return row


def delete_high_assurance_category(actor, row):
    """Supprime une catégorie sensible au nom de `actor` (journalisé) ; le niveau acquis est conservé."""
    row._audit_actor = actor
    with transaction.atomic():
        row.delete()


def _audit_category(row, action, extra=''):
    record_audit(
        getattr(row, '_audit_actor', None), action, target=row, details=f"category_id={row.category_id}{extra}",
    )


def before_high_assurance_category_saved(row):
    """AVANT l'écriture d'une ligne existante : persiste le niveau exigé par son état ACTUEL en base (abaissement ou
    changement de catégorie)."""
    previous = HighAssuranceCategory.objects.filter(pk=row.pk).values_list('category_id', flat=True).first()
    if previous is not None:
        persist_category_assurance_levels(previous)


def after_high_assurance_category_saved(row, created):
    """APRÈS l'écriture : relève les organisations concernées et journalise le changement (acteur nul hors admin)."""
    persist_category_assurance_levels(row.category_id)
    _audit_category(row, 'HIGH_ASSURANCE_CATEGORY_CHANGED', f"; level={row.level}; created={str(created).lower()}")


def before_high_assurance_category_deleted(row):
    """AVANT la suppression (dans sa transaction) : le niveau acquis est recopié, puis la suppression journalisée."""
    persist_category_assurance_levels(
        HighAssuranceCategory.objects.filter(pk=row.pk).values_list('category_id', flat=True).first()
        or row.category_id,
    )
    _audit_category(row, 'HIGH_ASSURANCE_CATEGORY_DELETED')


def update_high_assurance_categories(queryset, apply_update) -> int:
    """`QuerySet.update` : niveau persisté avant, écriture, puis relèvement et trace par ligne, une transaction."""
    with transaction.atomic():
        rows = list(queryset.values_list('pk', 'category_id'))
        for _, category_id in rows:
            persist_category_assurance_levels(category_id)
        count = apply_update()
        for row in HighAssuranceCategory.objects.filter(pk__in=[pk for pk, _ in rows]):
            after_high_assurance_category_saved(row, created=False)
    return count


def _staff_interest_conflict(staff, organization_id, *user_ids) -> bool:
    """Conflit d'intérêts d'un membre du personnel envers une organisation : il l'a créée, en est ou en a été membre,
    attend la confirmation d'une invitation Administrateur sur elle, ou est l'un des comptes `user_ids` (initiateur,
    cible). Plus strict que le contrat (« membre actif ») : même règle que la levée de la revue de création (D8)."""
    if staff.pk in {uid for uid in user_ids if uid is not None}:
        return True
    if Organization.objects.filter(pk=organization_id, created_by_id=staff.pk).exists():
        return True
    if Membership.objects.filter(organization_id=organization_id, user_id=staff.pk).exists():
        return True
    return OrganizationInvitation.objects.filter(
        organization_id=organization_id, accepted_by_id=staff.pk,
        status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION,
    ).exists()


VERIFICATION_GROUP = 'Vérification'


def has_verification_permission(staff, permission) -> bool:
    """Décision d'autorité (nomination en revue, niveau d'assurance) : compte actif détenteur de la permission. Un
    superutilisateur n'a PAS d'exception : il doit appartenir explicitement au groupe « Vérification » (décision du
    chef de projet, revue S4 : séparation des fonctions)."""
    if not (staff and staff.is_authenticated and staff.is_active):
        return False
    if staff.is_superuser:
        return staff.groups.filter(name=VERIFICATION_GROUP).exists()
    return staff.has_perm(permission)


def _ensure_staff_permission(staff, permission, message):
    if not has_verification_permission(staff, permission):
        raise ContextDenied(DENY_PERMISSION, message)


class _InterestConflict(Exception):
    """Conflit d'intérêts découvert SOUS VERROU : levée dans la transaction (rien n'est écrit), journalisée et
    traduite en refus à l'extérieur, avec le même message que le premier contrôle (revue S4)."""


def reviewer_conflict_organization_ids(staff) -> set:
    """Organisations envers lesquelles ce membre du personnel est en conflit d'intérêts (créées, membre actuel ou
    ancien, attente de confirmation) : trois requêtes, pour marquer la file sans requête par ligne."""
    ids = set(Organization.objects.filter(created_by_id=staff.pk).values_list('pk', flat=True))
    ids |= set(Membership.objects.filter(user_id=staff.pk).values_list('organization_id', flat=True))
    ids |= set(OrganizationInvitation.objects.filter(
        accepted_by_id=staff.pk, status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION,
    ).values_list('organization_id', flat=True))
    return ids


def _assurance_conflict_error():
    return OrganizationError(
        "Vous ne pouvez pas décider pour une organisation dont vous êtes ou avez été membre, ou que vous avez "
        "créée.",
        'interest_conflict', status.HTTP_403_FORBIDDEN,
    )


def _assurance_conflict_denied(staff, organization):
    record_audit(
        staff, 'ORG_ASSURANCE_LEVEL_DENIED', target=organization, details="reason=interest_conflict",
        context=(CONTEXT_ORGANIZATION, organization.pk),
    )
    return _assurance_conflict_error()


def set_organization_assurance_level(staff, organization_id, level, reason_code) -> Organization:
    """Le personnel Vérification fixe le niveau d'assurance (permission `identity.set_assurance_level`, groupe
    « Vérification » ; ADR 0010 D6). C'est le SEUL chemin qui l'abaisse. Motif fermé (`ASSURANCE_REASONS`). Conflit
    d'intérêts (créateur, membre ou ancien membre, personne en attente de confirmation) : 403 `interest_conflict`,
    refus journalisé (aussi s'il n'apparaît que sous verrou). Audit `ORG_ASSURANCE_LEVEL_CHANGED` ; un niveau renforcé
    s'applique aux nominations pas encore acceptées. Même niveau : aucun effet, aucune trace. Le niveau EFFECTIF reste au
    moins celui des catégories sensibles de l'organisation. Superutilisateur : seulement s'il est dans le groupe
    « Vérification ». Aucun paiement, aucun plan (règles 2 et 3)."""
    _ensure_staff_permission(staff, SET_ASSURANCE_PERMISSION, "Vous n'avez pas le droit de fixer le niveau d'assurance.")
    if level not in ASSURANCE_LEVELS:
        raise serializers.ValidationError({'level': ["Niveau d'assurance inconnu."]})
    if reason_code not in ASSURANCE_REASONS:
        raise serializers.ValidationError({'reason_code': ["Motif inconnu."]})
    parsed = parse_uuid(organization_id)
    known = Organization.objects.filter(pk=parsed).first() if parsed is not None else None
    if known is not None and _staff_interest_conflict(staff, known.pk):
        raise _assurance_conflict_denied(staff, known)
    try:
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            if _staff_interest_conflict(staff, organization.pk):
                raise _InterestConflict()
            _apply_assurance_level(staff, organization, level, reason_code)
    except _InterestConflict:
        raise _assurance_conflict_denied(staff, known or organization)
    return organization


def _apply_assurance_level(staff, organization, level, reason_code):
    """Écriture du niveau sous verrou (même niveau : aucun effet, aucune trace)."""
    old = organization.assurance_level
    if old == level:
        return
    Organization.objects.filter(pk=organization.pk).update(assurance_level=level, updated_at=timezone.now())
    organization.assurance_level = level
    record_audit(
        staff, 'ORG_ASSURANCE_LEVEL_CHANGED', target=organization,
        details=f"old={old}; new={level}; reason={reason_code}", context=(CONTEXT_ORGANIZATION, organization.pk),
    )
    if level != Organization.ASSURANCE_STANDARD:
        _mark_open_nominations_for_review(organization)


# --- Lectures sans effet de bord ---------------------------------------------------------------------------------

def _open_q(now):
    """Nomination ouverte ET non échue (une ouverte échue est présentée `EXPIRED`)."""
    return Q(status__in=OPEN_STATUSES, expires_at__gt=now)


def effective_nomination_status(nomination, now=None) -> str:
    """Statut présenté (contrat §7.3) : une nomination ouverte dont l'échéance est passée est `EXPIRED`."""
    now = now or timezone.now()
    if nomination.status in OPEN_STATUSES and nomination.expires_at <= now:
        return PrimaryAdminNomination.STATUS_EXPIRED
    return nomination.status


def get_primary_admin_recipient_ids(organization_id) -> list:
    """Administrateurs principaux EFFECTIFS (destinataires des notifications de gouvernance), triés ; identifiants
    seulement, relus au moment de l'appel."""
    organization_id = parse_uuid(organization_id)
    if organization_id is None:
        return []
    return sorted(_effective_owner_ids(organization_id), key=str)


def _is_primary_admin(membership) -> bool:
    return membership.role == ROLE_OWNER and membership_scope(membership) == capabilities.ORGANIZATION_SCOPE


@dataclass(frozen=True)
class NominationList:
    """Nominations d'une organisation et ce qu'il faut pour présenter `can_cancel`, `is_target_me` et `is_mine` sans
    requête par ligne."""

    queryset: object
    actor_id: object
    actor_is_primary_admin: bool

    def can_cancel(self, nomination, now=None) -> bool:
        """Contrat §7.3 : l'appelant est l'initiateur ou un administrateur principal effectif, et la nomination est
        ouverte (non échue)."""
        if effective_nomination_status(nomination, now) not in OPEN_STATUSES:
            return False
        return self.actor_is_primary_admin or nomination.initiated_by_id == self.actor_id


def list_primary_admin_nominations(actor, organization_id, status_filter=None) -> NominationList:
    """Nominations de l'organisation (`org.view_internal`, contrat §7.3.2), du plus récent au plus ancien.
    Administrateur principal et administrateur : toutes ; autres rôles : SEULEMENT celles qui les visent. `open`
    (défaut) : en attente non échues ; `closed` : les autres (conservées `invitation_history_days` jours). Cible et
    initiateur joints (nom abrégé seulement à l'affichage) : nombre de requêtes indépendant de la page."""
    organization, role = get_organization_for_member(actor, organization_id, 'org.view_internal')
    status_filter = status_filter or LIST_OPEN
    if status_filter not in (LIST_OPEN, LIST_CLOSED):
        raise serializers.ValidationError({'status': ["Statut inconnu : « open » ou « closed »."]})
    now = timezone.now()
    rows = PrimaryAdminNomination.objects.filter(organization=organization)
    if role not in (ROLE_OWNER, ROLE_ADMIN):
        rows = rows.filter(target_user_id=actor.pk)
    rows = rows.filter(_open_q(now)) if status_filter == LIST_OPEN else rows.exclude(_open_q(now))
    queryset = rows.select_related('target_membership__user', 'initiated_by').order_by('-created_at', '-id')
    return NominationList(queryset, actor.pk, role == ROLE_OWNER)


def list_nominations_for_review(staff, status_filter=None):
    """File de l'équipe Vérification (contrat §7.3.5, permission `identity.review_primaryadminnomination`) : défaut
    `PENDING_REVIEW` non échues ; filtre par statut EFFECTIF. Organisation, cible et initiateur joints."""
    _ensure_staff_permission(
        staff, REVIEW_NOMINATION_PERMISSION, "Vous n'avez pas le droit d'examiner les nominations.",
    )
    status_filter = status_filter or PrimaryAdminNomination.STATUS_PENDING_REVIEW
    statuses = [value for value, _ in PrimaryAdminNomination.STATUS_CHOICES]
    if status_filter not in statuses:
        raise serializers.ValidationError({'status': ["Statut inconnu."]})
    now = timezone.now()
    rows = PrimaryAdminNomination.objects.all()
    if status_filter in OPEN_STATUSES:
        rows = rows.filter(status=status_filter, expires_at__gt=now)
    elif status_filter == PrimaryAdminNomination.STATUS_EXPIRED:
        rows = rows.filter(Q(status=PrimaryAdminNomination.STATUS_EXPIRED) | Q(status__in=OPEN_STATUSES, expires_at__lte=now))
    else:
        rows = rows.filter(status=status_filter)
    return rows.select_related('organization', 'target_membership__user', 'initiated_by').order_by(
        'expires_at', 'id',
    )


def _reload(nomination_id):
    return PrimaryAdminNomination.objects.select_related('organization', 'target_membership__user', 'initiated_by').get(
        pk=nomination_id,
    )


# --- Trace et événement --------------------------------------------------------------------------------------------

def _audit(actor, action, organization, nomination, **extra):
    """Trace d'une nomination : UUID et codes seulement (jamais nom, téléphone, e-mail, mot de passe)."""
    details = f"organization={organization.pk}; kind={nomination.kind}"
    for key, value in extra.items():
        details += f"; {key}={value}"
    record_audit(actor, action, target=nomination, details=details, context=(CONTEXT_ORGANIZATION, organization.pk))


def _publish(organization, nomination, change, actor):
    """`identity.primary_admin_nomination_changed` (v1, ADR 0010 §7) : UUID et codes seulement."""
    publish_event(  # type littéral : contrôle du catalogue (platform_core, émetteur par domaine)
        'identity.primary_admin_nomination_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'organization_id': str(organization.pk), 'nomination_id': str(nomination.pk), 'kind': nomination.kind,
            'change': change,
            'target_user_id': str(nomination.target_user_id) if nomination.target_user_id else None,
            'initiator_id': str(nomination.initiated_by_id) if nomination.initiated_by_id else None,
            'actor_id': str(actor.pk) if actor is not None else None,
            'requires_review': bool(nomination.requires_review),
        },
    )


# --- Invalidation (ADR 0010 §5.2) ----------------------------------------------------------------------------------

def _void(actor, organization, nomination, reason, now):
    """`PENDING_* -> VOID` (conditionnel), audit `ORG_PRIMARY_ADMIN_NOMINATION_VOIDED`, événement `voided`. Renvoie
    vrai si cette requête l'a invalidée."""
    done = PrimaryAdminNomination.objects.filter(pk=nomination.pk, status__in=OPEN_STATUSES).update(
        status=PrimaryAdminNomination.STATUS_VOID, void_reason=reason, closed_at=now, closed_by=actor, updated_at=now,
    )
    if done:
        nomination.status, nomination.void_reason = PrimaryAdminNomination.STATUS_VOID, reason
        _audit(actor, 'ORG_PRIMARY_ADMIN_NOMINATION_VOIDED', organization, nomination, reason=reason)
        _publish(organization, nomination, CHANGE_VOIDED, actor)
    return bool(done)


def _void_where(actor, organization, reason, **filters) -> int:
    now = timezone.now()
    voided = 0
    for nomination in PrimaryAdminNomination.objects.filter(organization=organization, status__in=OPEN_STATUSES, **filters):
        voided += _void(actor, organization, nomination, reason, now)
    return voided


def void_nominations_for_target(actor, organization, user_id, reason) -> int:
    """Invalide les nominations ouvertes qui visent ce compte (il part, est retiré, change de rôle ou devient
    administrateur principal par une autre voie). Dans la transaction de l'appelant, organisation verrouillée."""
    return _void_where(actor, organization, reason, target_user_id=user_id)


def void_nominations_by_initiator(actor, organization, user_id, reason=VOID_INITIATOR_LOST_AUTHORITY) -> int:
    """Invalide les nominations ouvertes lancées par ce compte (il cesse d'être administrateur principal). Une
    nomination `TRANSFER` en cours d'application est déjà `COMPLETED` à ce moment-là : elle n'est pas touchée."""
    return _void_where(actor, organization, reason, initiated_by_id=user_id)


def void_open_nominations(actor, organization, reason=VOID_ORGANIZATION_UNAVAILABLE) -> int:
    """Invalide TOUTES les nominations ouvertes de l'organisation (elle entre en fermeture ou est archivée, ADR 0011 §5.1).
    Dans la transaction de l'appelant, organisation verrouillée."""
    return _void_where(actor, organization, reason)


def void_all_for_user(actor, user_id, reason) -> int:
    """Interface pour la fermeture de compte (ADR 0012, ADR 0010 §15) : invalide toutes les nominations ouvertes où le
    compte est cible ou initiateur, une transaction par organisation, verrou d'organisation en premier."""
    organization_ids = set(PrimaryAdminNomination.objects.filter(
        Q(target_user_id=user_id) | Q(initiated_by_id=user_id), status__in=OPEN_STATUSES,
    ).values_list('organization_id', flat=True))
    total = 0
    for organization_id in sorted(organization_ids, key=str):
        with transaction.atomic():
            try:
                organization = _lock_organization(organization_id)
            except ContextDenied:
                continue
            total += _void_where(actor, organization, reason, target_user_id=user_id)
            total += _void_where(actor, organization, reason, initiated_by_id=user_id)
    return total


# --- Création ------------------------------------------------------------------------------------------------------

def _authorize_primary_admin(actor, organization):
    """Acteur administrateur principal EFFECTIF de cette organisation : membre actif (`DENY_RELATION`), organisation
    utilisable (`DENY_SECURITY` suspendue, `DENY_OBJECT_STATE` archivée ; le transfert depuis une archivée est retiré,
    ADR 0011), compte actif et non restreint (`DENY_SECURITY`), `org.manage_roles` et rôle OWNER sur toute
    l'organisation (`DENY_PERMISSION`)."""
    membership = _authorize_member(actor, organization, 'org.manage_roles')
    if not is_organization_operational(organization):
        raise ContextDenied(DENY_OBJECT_STATE, "Cette organisation n'accepte pas cette action.")
    if not _is_primary_admin(membership):
        raise ContextDenied(
            DENY_PERMISSION, "Seul un administrateur principal en activité peut proposer une nomination.",
        )
    return membership


def _validate_kind(kind, my_new_role):
    if kind not in KINDS:
        raise serializers.ValidationError({'kind': ["Genre de nomination inconnu : « PROMOTE » ou « TRANSFER »."]})
    if kind == KIND_PROMOTE:
        return ''  # ignoré pour un ajout
    if my_new_role not in TRANSFER_SELF_ROLES:
        raise serializers.ValidationError(
            {'my_new_role': ["Choisissez votre rôle après le remplacement : ADMIN, EDITOR, ANALYST ou MEMBER."]},
        )
    return my_new_role


def _resolve_target(actor, organization, membership_id) -> Membership:
    """Cible : appartenance ACTIVE de CETTE organisation (sinon 404 `member_not_found`, IDOR), ni soi ni déjà
    administrateur principal (400 `invalid_nomination`), compte disponible (400 `user_unavailable`, neutre)."""
    parsed = parse_uuid(membership_id)
    if parsed is None:
        raise OrganizationError("Ce membre est introuvable.", 'member_not_found', status.HTTP_404_NOT_FOUND)
    target = _get_member(organization, parsed)
    if target.user_id == actor.pk:
        raise _invalid_nomination_error("Vous êtes déjà administrateur principal.")
    if target.role == ROLE_OWNER:
        raise _invalid_nomination_error("Cette personne est déjà administrateur principal.")
    _ensure_target_available(target.user_id)
    return target


def create_primary_admin_nomination(
    actor, organization_id, membership_id, kind, my_new_role=None, confirm=False, password=None,
    after_authorization=None,
) -> PrimaryAdminNomination:
    """Propose un membre comme administrateur principal (contrat §7.3.1). `PROMOTE` : un administrateur principal de
    plus ; `TRANSFER` : l'initiateur prend `my_new_role` à l'aboutissement. AUCUN rôle ne change ici.

    Ordre : autorisation (`DENY_*`), champs (`kind`, `my_new_role`), cible (404, 400), ressaisie du mot de passe (AVANT
    le verrou), quota par organisation (`after_authorization`, compté seulement après une ressaisie réussie), puis sous
    verrou
    : tout est revérifié, invariants « une nomination ouverte par cible » et « un remplacement ouvert par
    organisation » (409 `nomination_already_open`), `requires_review` (niveau effectif renforcé), échéance
    (`primary_admin_nomination_ttl_days`). Audit `ORG_PRIMARY_ADMIN_NOMINATION_REQUESTED` ; événement `requested`
    (la cible et tous les administrateurs principaux sont notifiés)."""
    organization = _get_organization(organization_id)
    _authorize_primary_admin(actor, organization)
    initiator_new_role = _validate_kind(kind, my_new_role)
    _resolve_target(actor, organization, membership_id)
    _require_reauthentication(actor, organization, confirm, password, REAUTH_NOMINATE_PRIMARY_ADMIN)
    if after_authorization is not None:
        # Après l'autorisation ET une ressaisie réussie (revue S4) : des mots de passe faux ne consomment pas le quota de
        # l'organisation.
        after_authorization()
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_primary_admin(actor, organization)
        target = _resolve_target(actor, organization, membership_id)
        now = timezone.now()
        open_rows = PrimaryAdminNomination.objects.filter(_open_q(now), organization=organization)
        if open_rows.filter(target_user_id=target.user_id).exists() or (
            kind == KIND_TRANSFER and open_rows.filter(kind=KIND_TRANSFER).exists()
        ):
            raise _already_open_error()
        nomination = PrimaryAdminNomination.objects.create(
            organization=organization, target_membership=target, target_user_id=target.user_id,
            initiated_by=actor, kind=kind, initiator_new_role=initiator_new_role,
            status=PrimaryAdminNomination.STATUS_PENDING_ACCEPTANCE,
            requires_review=requires_enhanced_verification(organization),
            expires_at=now + timedelta(days=get_identity_settings().primary_admin_nomination_ttl_days),
        )
        _audit(
            actor, 'ORG_PRIMARY_ADMIN_NOMINATION_REQUESTED', organization, nomination,
            target_user=target.user_id, requires_review=str(nomination.requires_review).lower(), reauth='true',
        )
        _publish(organization, nomination, CHANGE_REQUESTED, actor)
    return _reload(nomination.pk)


# --- Application et revalidation ----------------------------------------------------------------------------------

def _get_locked_nomination(organization, nomination_id, **filters) -> PrimaryAdminNomination:
    """Nomination de CETTE organisation (verrou de ligne, après celui de l'organisation) ; sinon 404 uniforme."""
    parsed = parse_uuid(nomination_id)
    nomination = (
        PrimaryAdminNomination.objects.select_for_update().filter(pk=parsed, organization=organization, **filters).first()
        if parsed is not None else None
    )
    if nomination is None:
        raise _not_found_error()
    return nomination


def _initiator_is_effective_primary_admin(organization, nomination) -> bool:
    initiator_id = nomination.initiated_by_id
    if initiator_id is None:
        return False
    membership = Membership.objects.filter(
        organization=organization, user_id=initiator_id, status=Membership.STATUS_ACTIVE,
    ).first()
    if membership is None or not _is_primary_admin(membership):
        return False
    return (
        User.objects.filter(pk=initiator_id, is_active=True).exists()
        and not moderation_services.is_user_restricted(initiator_id)
    )


def _revalidate(actor, organization, nomination, now):
    """Conditions d'application revérifiées sous verrou (ADR 0010 §6.3). Cible qui n'est plus membre active de cette
    organisation, ou déjà administrateur principal : `VOID` ; initiateur qui n'est plus administrateur principal
    effectif : `VOID`. Renvoie le motif d'invalidation (la nomination est alors invalidée, l'appelant valide la
    transaction puis répond 409 `nomination_not_pending`), ou None."""
    target = Membership.objects.filter(
        pk=nomination.target_membership_id, organization=organization, status=Membership.STATUS_ACTIVE,
    ).first()
    reason = None
    if target is None or target.user_id != nomination.target_user_id:
        reason = VOID_TARGET_LEFT
    elif target.role == ROLE_OWNER:
        reason = VOID_SUPERSEDED
    elif not _initiator_is_effective_primary_admin(organization, nomination):
        reason = VOID_INITIATOR_LOST_AUTHORITY
    if reason is not None:
        _void(actor, organization, nomination, reason, now)
    return reason


def _apply_nomination(actor, organization, nomination, now, **closing):
    """Aboutissement (sous verrou, conditions revérifiées) : prise conditionnelle `PENDING_* -> COMPLETED`, puis la
    cible devient administrateur principal (périmètre organisation forcé) et, pour `TRANSFER`, l'initiateur prend
    `initiator_new_role`. Invariants `last_owner` et `last_effective_owner` vérifiés par `_apply_role_change` : une
    violation annule TOUT (la nomination reste ouverte). Un seul `owners_changed` ; audit
    `ORG_PRIMARY_ADMIN_NOMINATION_COMPLETED` (+ `ORG_OWNERSHIP_TRANSFERRED` pour `TRANSFER`, compatibilité des
    rapports) ; événement `completed`. Les autres nominations ouvertes de la cible sont invalidées (`superseded`) par
    `_apply_role_change`."""
    taken = PrimaryAdminNomination.objects.filter(pk=nomination.pk, status=nomination.status, expires_at__gt=now).update(
        status=PrimaryAdminNomination.STATUS_COMPLETED, closed_at=now, closed_by=actor, updated_at=now, **closing,
    )
    if not taken:
        raise _not_pending_error()
    nomination.status = PrimaryAdminNomination.STATUS_COMPLETED
    extra = f"via=nomination; nomination={nomination.pk}"
    target = Membership.objects.get(pk=nomination.target_membership_id)
    _apply_role_change(
        actor, organization, target, ROLE_OWNER, publish_owners=False, via='nomination', extra=extra,
    )
    if nomination.kind == KIND_TRANSFER:
        initiator = Membership.objects.get(
            organization=organization, user_id=nomination.initiated_by_id, status=Membership.STATUS_ACTIVE,
        )
        _apply_role_change(
            actor, organization, initiator, nomination.initiator_new_role, publish_owners=False, via='nomination',
            extra=extra,
        )
    _publish_owners_changed(organization, actor)
    _audit(
        actor, 'ORG_PRIMARY_ADMIN_NOMINATION_COMPLETED', organization, nomination,
        target_user=nomination.target_user_id, initiator=nomination.initiated_by_id,
        initiator_new_role=nomination.initiator_new_role or '-',
    )
    if nomination.kind == KIND_TRANSFER:
        record_audit(
            actor, 'ORG_OWNERSHIP_TRANSFERRED', target=organization,
            details=(
                f"from_user={nomination.initiated_by_id}; to_user={nomination.target_user_id}; "
                f"nomination={nomination.pk}"
            ),
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
    _publish(organization, nomination, CHANGE_COMPLETED, actor)


# --- Côté cible : accepter, refuser --------------------------------------------------------------------------------

def accept_primary_admin_nomination(user, organization_id, nomination_id, confirm=False) -> PrimaryAdminNomination:
    """La cible accepte (contrat §7.3.3) : `confirm: true` (pas de mot de passe : elle reçoit un rôle, elle n'en donne
    pas). Sous verrou : appelant membre (`DENY_*`), nomination de cette organisation qui le VISE (sinon 404
    identique), `PENDING_ACCEPTANCE` non échue (409), revalidation complète (cible, initiateur ; sinon `VOID` et 409).
    Organisation à vérification renforcée (niveau effectif, recalculé) : `PENDING_REVIEW`, échéance repoussée de
    `primary_admin_review_ttl_days`, aucun rôle ne change ; sinon aboutissement immédiat. Audit
    `ORG_PRIMARY_ADMIN_NOMINATION_ACCEPTED`."""
    voided = None
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(user, organization, 'org.view_internal')
        if not is_organization_operational(organization):
            raise ContextDenied(DENY_OBJECT_STATE, "Cette organisation n'accepte pas cette action.")
        nomination = _get_locked_nomination(organization, nomination_id, target_user_id=user.pk)
        if confirm is not True:
            raise _confirmation_required_error()
        now = timezone.now()
        if effective_nomination_status(nomination, now) != PrimaryAdminNomination.STATUS_PENDING_ACCEPTANCE:
            raise _not_pending_error()
        voided = _revalidate(user, organization, nomination, now)
        if voided is None:
            review = nomination.requires_review or requires_enhanced_verification(organization)
            _audit(
                user, 'ORG_PRIMARY_ADMIN_NOMINATION_ACCEPTED', organization, nomination,
                requires_review=str(review).lower(),
            )
            if review:
                moved = PrimaryAdminNomination.objects.filter(
                    pk=nomination.pk, status=PrimaryAdminNomination.STATUS_PENDING_ACCEPTANCE, expires_at__gt=now,
                ).update(
                    status=PrimaryAdminNomination.STATUS_PENDING_REVIEW, requires_review=True, accepted_at=now,
                    expires_at=now + timedelta(days=get_identity_settings().primary_admin_review_ttl_days),
                    updated_at=now,
                )
                if not moved:
                    raise _not_pending_error()
                nomination.status, nomination.requires_review = PrimaryAdminNomination.STATUS_PENDING_REVIEW, True
                _publish(organization, nomination, CHANGE_REVIEW_REQUESTED, user)
            else:
                _apply_nomination(user, organization, nomination, now, accepted_at=now)
    if voided is not None:
        raise _not_pending_error()
    return _reload(nomination.pk)


def decline_primary_admin_nomination(user, organization_id, nomination_id):
    """La cible refuse (contrat §7.3.3) : `PENDING_ACCEPTANCE -> DECLINED`, ou RETIRE son acceptation tant que la revue
    est en cours (`PENDING_REVIEW -> DECLINED` : consentement révocable, décision du chef de projet, revue S4),
    conditionnel. Mêmes refus d'accès que l'acceptation (sauf l'état opérationnel : refuser reste possible). Audit
    `ORG_PRIMARY_ADMIN_NOMINATION_DECLINED` (`phase=acceptance|review`) ; événement `declined`."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(user, organization, 'org.view_internal')
        nomination = _get_locked_nomination(organization, nomination_id, target_user_id=user.pk)
        now = timezone.now()
        current = effective_nomination_status(nomination, now)
        done = current in OPEN_STATUSES and PrimaryAdminNomination.objects.filter(
            pk=nomination.pk, status=current, expires_at__gt=now,
        ).update(status=PrimaryAdminNomination.STATUS_DECLINED, closed_at=now, closed_by=user, updated_at=now)
        if not done:
            raise _not_pending_error()
        nomination.status = PrimaryAdminNomination.STATUS_DECLINED
        phase = 'review' if current == PrimaryAdminNomination.STATUS_PENDING_REVIEW else 'acceptance'
        _audit(user, 'ORG_PRIMARY_ADMIN_NOMINATION_DECLINED', organization, nomination, phase=phase)
        _publish(organization, nomination, CHANGE_DECLINED, user)


# --- Annulation ------------------------------------------------------------------------------------------------

def cancel_primary_admin_nomination(actor, organization_id, nomination_id):
    """Annulation par l'initiateur ou tout administrateur principal effectif (contrat §7.3.4) : `PENDING_* ->
    CANCELLED` (conditionnel). Une nomination que l'appelant ne peut pas lister (rôle sans gestion d'équipe, et elle ne
    le vise pas) : 404 identique ; visible mais pas d'autorité : 403 `DENY_PERMISSION` ; plus ouverte : 409. Audit
    `ORG_PRIMARY_ADMIN_NOMINATION_CANCELLED` ; événement `cancelled`."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        membership = _authorize_member(actor, organization, 'org.view_internal')
        nomination = _get_locked_nomination(organization, nomination_id)
        if membership.role not in (ROLE_OWNER, ROLE_ADMIN) and nomination.target_user_id != actor.pk:
            raise _not_found_error()
        if not (_is_primary_admin(membership) or nomination.initiated_by_id == actor.pk):
            raise ContextDenied(DENY_PERMISSION, "Vous ne pouvez pas annuler cette nomination.")
        now = timezone.now()
        done = effective_nomination_status(nomination, now) in OPEN_STATUSES and PrimaryAdminNomination.objects.filter(
            _open_q(now), pk=nomination.pk,
        ).update(status=PrimaryAdminNomination.STATUS_CANCELLED, closed_at=now, closed_by=actor, updated_at=now)
        if not done:
            raise _not_pending_error()
        nomination.status = PrimaryAdminNomination.STATUS_CANCELLED
        _audit(actor, 'ORG_PRIMARY_ADMIN_NOMINATION_CANCELLED', organization, nomination)
        _publish(organization, nomination, CHANGE_CANCELLED, actor)


# --- Revue par l'équipe Vérification ----------------------------------------------------------------------------

def _interest_conflict_denied(staff, nomination):
    """Refus pour conflit d'intérêts : journalisé HORS transaction, même réponse que le contrôle soit fait avant ou
    sous le verrou."""
    record_audit(
        staff, 'ORG_PRIMARY_ADMIN_NOMINATION_REVIEW_DENIED', target=nomination,
        details=f"organization={nomination.organization_id}; reason=interest_conflict",
        context=(CONTEXT_ORGANIZATION, nomination.organization_id),
    )
    return ContextDenied(
        DENY_PERMISSION,
        "Vous ne pouvez pas décider d'une nomination qui vous concerne ou qui concerne une organisation dont vous "
        "êtes ou avez été membre, ou que vous avez créée.",
    )


def review_primary_admin_nomination(staff, nomination_id, decision, reason_code) -> PrimaryAdminNomination:
    """Décision de l'équipe Vérification sur une nomination `PENDING_REVIEW` (contrat §7.3.5). Permission
    `identity.review_primaryadminnomination` (groupe « Vérification » seul ; un superutilisateur doit en être membre) ;
    conflit d'intérêts (initiateur, cible,
    créateur, membre ou ancien membre de l'organisation, personne en attente de confirmation) : 403 `DENY_PERMISSION`,
    refus journalisé hors transaction (aussi s'il n'apparaît que sous verrou). `APPROVE` : revalidation complète (cible, initiateur : sinon `VOID` et 409 ;
    organisation suspendue ou archivée, cible indisponible : refus, la nomination reste en revue) puis aboutissement ;
    `REJECT` : `REJECTED`. Audit `ORG_PRIMARY_ADMIN_NOMINATION_REVIEWED` (`decision`, `review_reason`)."""
    _ensure_staff_permission(
        staff, REVIEW_NOMINATION_PERMISSION, "Vous n'avez pas le droit de décider d'une nomination.",
    )
    if decision not in DECISIONS:
        raise serializers.ValidationError({'decision': ["Décision inconnue : « APPROVE » ou « REJECT »."]})
    if reason_code not in REVIEW_REASONS:
        raise serializers.ValidationError({'reason_code': ["Motif inconnu."]})
    parsed = parse_uuid(nomination_id)
    known = PrimaryAdminNomination.objects.filter(pk=parsed).first() if parsed is not None else None
    if known is None:
        raise _not_found_error()
    if _staff_interest_conflict(staff, known.organization_id, known.initiated_by_id, known.target_user_id):
        raise _interest_conflict_denied(staff, known)
    try:
        voided = _review_locked(staff, known, decision, reason_code)
    except _InterestConflict:
        raise _interest_conflict_denied(staff, known)
    if voided is not None:
        raise _not_pending_error()
    return _reload(known.pk)


def _review_locked(staff, known, decision, reason_code):
    """Corps transactionnel de la décision. Renvoie le motif d'invalidation éventuel (la transaction est alors
    validée : l'invalidation est conservée)."""
    voided = None
    with transaction.atomic():
        organization = _lock_organization(known.organization_id)
        nomination = _get_locked_nomination(organization, known.pk)
        if _staff_interest_conflict(staff, organization.pk, nomination.initiated_by_id, nomination.target_user_id):
            raise _InterestConflict()
        now = timezone.now()
        if effective_nomination_status(nomination, now) != PrimaryAdminNomination.STATUS_PENDING_REVIEW:
            raise _not_pending_error()
        if decision == DECISION_REJECT:
            done = PrimaryAdminNomination.objects.filter(
                pk=nomination.pk, status=PrimaryAdminNomination.STATUS_PENDING_REVIEW, expires_at__gt=now,
            ).update(
                status=PrimaryAdminNomination.STATUS_REJECTED, reviewed_by=staff, review_reason=reason_code, closed_at=now,
                closed_by=staff, updated_at=now,
            )
            if not done:
                raise _not_pending_error()
            nomination.status = PrimaryAdminNomination.STATUS_REJECTED
            _audit(
                staff, 'ORG_PRIMARY_ADMIN_NOMINATION_REVIEWED', organization, nomination, decision='reject',
                review_reason=reason_code,
            )
            _publish(organization, nomination, CHANGE_REJECTED, staff)
        else:
            voided = _revalidate(staff, organization, nomination, now)
            if voided is None:
                _ensure_organization_usable(organization, 'org.manage_roles')
                if not is_organization_operational(organization):
                    raise ContextDenied(DENY_OBJECT_STATE, "Cette organisation n'accepte pas cette action.")
                _ensure_target_available(nomination.target_user_id)
                _audit(
                    staff, 'ORG_PRIMARY_ADMIN_NOMINATION_REVIEWED', organization, nomination, decision='approve',
                    review_reason=reason_code,
                )
                _apply_nomination(staff, organization, nomination, now, reviewed_by=staff, review_reason=reason_code)
    return voided


# --- Tâches planifiées -----------------------------------------------------------------------------------------

def expire_primary_admin_nominations(now=None) -> int:
    """Nominations ouvertes échues -> `EXPIRED` (conditionnel : une acceptation ou une décision concurrente gagne ou
    perd entièrement), une transaction et une trace `ORG_PRIMARY_ADMIN_NOMINATION_EXPIRED` (acteur nul) par
    nomination, événement `expired` (l'initiateur doit savoir ; peu nombreuses). Idempotente. Renvoie leur nombre."""
    now = now or timezone.now()
    expired = 0
    for pk in list(PrimaryAdminNomination.objects.filter(status__in=OPEN_STATUSES, expires_at__lte=now).values_list(
        'pk', flat=True,
    )):
        with transaction.atomic():
            done = PrimaryAdminNomination.objects.filter(pk=pk, status__in=OPEN_STATUSES, expires_at__lte=now).update(
                status=PrimaryAdminNomination.STATUS_EXPIRED, closed_at=now, closed_by=None, updated_at=now,
            )
            if not done:
                continue
            nomination = PrimaryAdminNomination.objects.select_related('organization').get(pk=pk)
            _audit(None, 'ORG_PRIMARY_ADMIN_NOMINATION_EXPIRED', nomination.organization, nomination)
            _publish(nomination.organization, nomination, CHANGE_EXPIRED, None)
            expired += 1
    return expired


def purge_closed_nominations(now=None) -> int:
    """Supprime les nominations closes depuis plus de `invitation_history_days` jours, par lots (l'audit reste)."""
    now = now or timezone.now()
    limit = now - timedelta(days=get_identity_settings().invitation_history_days)
    purged = 0
    while True:
        ids = list(
            PrimaryAdminNomination.objects.exclude(status__in=OPEN_STATUSES).filter(closed_at__lt=limit)
            .values_list('pk', flat=True)[:PURGE_BATCH_SIZE]
        )
        if not ids:
            return purged
        PrimaryAdminNomination.objects.filter(pk__in=ids).delete()
        purged += len(ids)


# --- État de gouvernance : resynchronisation planifiée (ADR 0010 §6.5, L1-01-B10) ------------------------------

@dataclass(frozen=True)
class GovernanceSync:
    """Compte rendu de `sync_organization_governance`."""

    states_changed: int
    nominations_expired: int
    nominations_purged: int


def sync_primary_admin_states() -> int:
    """Recalcule `primary_admin_state` de TOUTES les organisations (tous statuts : suspension et archivage se
    cumulent), par lots, et ne corrige que les écarts : sanction posée ou échue sans passage par le service des comptes,
    écriture directe en base, rattrapage de la migration. Chaque écart est revérifié sous verrou, dans sa propre
    transaction ; la visibilité des offres suit (`owners_changed`). Aucun rôle ni statut ne change. Idempotente.
    Renvoie le nombre d'états corrigés."""
    changed = 0
    last = None
    while True:
        rows = Organization.objects.order_by('pk')
        if last is not None:
            rows = rows.filter(pk__gt=last)
        batch = list(rows.values_list('pk', 'primary_admin_state')[:SYNC_BATCH_SIZE])
        if not batch:
            return changed
        last = batch[-1][0]
        led = effective_owner_ids_by_organization([pk for pk, _ in batch])
        for pk, state in batch:
            if (pk in led) == (state == Organization.PRIMARY_ADMIN_OK):
                continue
            with transaction.atomic():
                try:
                    organization = _lock_organization(pk)
                except ContextDenied:
                    continue
                if refresh_primary_admin_state(organization, None, STATE_CAUSE_SYNC):
                    _publish_owners_changed(organization, None)
                    changed += 1


def sync_organization_governance(now=None) -> GovernanceSync:
    """Tâche horaire de gouvernance (ADR 0010 §6.5) : états d'administration, expiration des nominations échues, purge
    des nominations closes anciennes. Idempotente ; aucune promotion automatique (Q17)."""
    now = now or timezone.now()
    return GovernanceSync(
        states_changed=sync_primary_admin_states(),
        nominations_expired=expire_primary_admin_nominations(now),
        nominations_purged=purge_closed_nominations(now),
    )

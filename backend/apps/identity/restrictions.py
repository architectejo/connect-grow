"""Restrictions d'organisation : pose, modification, levée, expiration, résumé dénormalisé, lecture par les membres
(L1-17-B1 pour la suspension totale, L1-19-B2 pour les sept mesures ciblées ; ADR 0011 D3, D4, D6, §4.2 à §4.4, §5.2, §6.2,
§8).

Règles communes (ADR 0008 §5, ADR 0010 §6) : `transaction.atomic()` ; `_lock_organization` en premier ; audit synchrone ;
événements outbox dans la même transaction. Les `details` d'audit et les charges utiles ne contiennent que des UUID et des
codes : JAMAIS le motif communiqué, la note interne, le détail d'action requise, le nom de l'organisation (règle 10).
Aucun service ne reçoit de plan, de prix ni de droit commercial (règle 2) : aucune restriction n'est levée par un achat,
une nomination ou un changement d'administrateur principal (Q17).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
from collections import namedtuple

from django.db import transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ErrorDetail

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_PERMISSION, DENY_RELATION, ContextDenied
from apps.common.utils import parse_uuid
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from . import capabilities, lifecycle
from .models import Membership, Organization, OrganizationRestriction, RestrictionCategory
from .organizations import (
    OrganizationError, STATUS_REASON_REACTIVATED, STATUS_REASON_SUSPENDED, _authorize_member, _lock_organization,
    _publish_status_change,
)

IMPOSE_PERMISSION = 'identity.impose_organizationrestriction'
LIFT_PERMISSION = 'identity.lift_organizationrestriction'

# Levée limitée du groupe « Vérification » (ADR 0011 §9) : il ne lève que les restrictions de revérification posées à la
# restauration (origine `restoration`, catégorie `verification_identity`). Contrôle en service, pas seulement par groupe.
VERIFICATION_GROUP = 'Vérification'
ADMINISTRATOR_GROUP = 'Administrateur'
RESTORATION_LIFT_CATEGORY = 'verification_identity'

# Mesures que le personnel peut poser : les huit (ADR 0011 §4.2). Chacune a son effet testé (`tests_restrictions.py`).
IMPOSABLE_MEASURES = capabilities.MEASURES

COMMUNICATED_REASON_MAX_LENGTH = 500
REQUIRED_ACTION_DETAIL_MAX_LENGTH = 300
INTERNAL_NOTE_MAX_LENGTH = 2000

# Motifs de levée (§4.4).
LIFT_REASONS = (
    'resolved', 'appeal_upheld', 'issued_in_error', 'superseded', 'governance_restored', 'reverification_done',
    'expired', 'other',
)
# Motifs qu'un acteur du personnel peut saisir (`expired` est réservé au cron).
STAFF_LIFT_REASONS = tuple(reason for reason in LIFT_REASONS if reason != 'expired')

# Origines que le personnel peut saisir. Les origines système (`governance`, `restoration`) passent par les interfaces
# internes ci-dessous (D6) ; `legacy_status` n'est écrite que par la migration.
STAFF_SOURCE_TYPES = (OrganizationRestriction.SOURCE_STAFF, OrganizationRestriction.SOURCE_REPORT)
SYSTEM_SOURCE_TYPES = (OrganizationRestriction.SOURCE_GOVERNANCE, OrganizationRestriction.SOURCE_RESTORATION)

# Compatibilité action requise x mesure (C1, §4.4) : une action n'est acceptée que si la capacité qu'elle suppose reste
# exerçable sous la mesure.
ACTION_INCOMPATIBLE_MEASURES = {
    OrganizationRestriction.ACTION_SUBMIT_DOCUMENTS: frozenset({capabilities.MEASURE_FULL_SUSPENSION}),
    OrganizationRestriction.ACTION_REMOVE_CONTENT: frozenset({capabilities.MEASURE_FULL_SUSPENSION}),
    OrganizationRestriction.ACTION_UPDATE_PROFILE: frozenset({
        capabilities.MEASURE_FULL_SUSPENSION, capabilities.MEASURE_PROFILE_EDIT_BLOCK,
    }),
}
FALLBACK_REQUIRED_ACTION = OrganizationRestriction.ACTION_CONTACT_SUPPORT

# Champs que `update_restriction_disclosure` accepte : jamais la mesure, la catégorie ni le périmètre (on lève et on repose).
UPDATABLE_FIELDS = (
    'communicated_reason', 'disclosure', 'required_action', 'required_action_detail', 'appeal_mode', 'appeal_deadline',
    'ends_at',
)

AUDIT_IMPOSED = 'ORG_RESTRICTION_IMPOSED'
AUDIT_UPDATED = 'ORG_RESTRICTION_UPDATED'
AUDIT_LIFTED = 'ORG_RESTRICTION_LIFTED'
AUDIT_EXPIRED = 'ORG_RESTRICTION_EXPIRED'
AUDIT_DENIED = 'ORG_RESTRICTION_DENIED'

# Raisons additives de `identity.seller_context_status_changed` (ADR 0011 §7) : la synchronisation de visibilité recalcule
# sans les lire ; `notifications.notify_organization_status` les ignore (les notifications viennent de l'événement de
# restriction).
STATUS_REASON_RESTRICTED = 'restricted'
STATUS_REASON_RESTRICTION_LIFTED = 'restriction_lifted'

# Changements portés par `identity.organization_restriction_changed` (ADR 0011 §7).
CHANGE_IMPOSED = 'imposed'
CHANGE_LIFTED = 'lifted'
CHANGE_EXPIRED = 'expired'
CHANGE_UPDATED = 'updated'


# --- Lectures ----------------------------------------------------------------------------------------------------

def get_restriction_summary(organization) -> dict:
    """Objet `RestrictionSummary` du contrat (§0.2), lu dans le résumé dénormalisé, SANS requête :
    `{"suspended": bool, "measures": [codes triés]}`."""
    measures = sorted(capabilities.parse_measures(organization.active_restriction_measures))
    return {'suspended': capabilities.MEASURE_FULL_SUSPENSION in measures, 'measures': measures}


def is_suspended(organization) -> bool:
    return capabilities.MEASURE_FULL_SUSPENSION in capabilities.parse_measures(organization.active_restriction_measures)


def _is_reactivated(organization) -> bool:
    """Plus de suspension totale ET cycle de vie opérationnel : seule une telle organisation redevient visible et peut
    être annoncée « réactivée » (une organisation archivée reste archivée, axes indépendants)."""
    return not is_suspended(organization) and lifecycle.is_operational(organization)


def _effective_q(now):
    """Restriction EFFECTIVE : en vigueur, commencée et non échue."""
    return Q(status=OrganizationRestriction.STATUS_ACTIVE, starts_at__lte=now) & (
        Q(ends_at__isnull=True) | Q(ends_at__gt=now)
    )


def effective_measures(organization_id, now=None) -> set:
    now = now or timezone.now()
    return set(
        OrganizationRestriction.objects.filter(_effective_q(now), organization_id=organization_id)
        .values_list('measure', flat=True)
    )


def refresh_restriction_summary(organization, now=None) -> bool:
    """Recalcule `active_restriction_measures` et `public_visibility_blocked` depuis la table (pas d'incrément), dans la
    transaction de l'appelant, organisation verrouillée. Une requête de lecture ; une écriture seulement si le résumé
    change. N'altère pas `updated_at` (une restriction n'est pas une activité de l'organisation). Renvoie vrai si le
    résumé a changé."""
    now = now or timezone.now()
    measures = effective_measures(organization.pk, now)
    summary = capabilities.format_measures(measures)
    blocked = bool(measures & set(capabilities.PUBLIC_HIDING_MEASURES))
    if summary == organization.active_restriction_measures and blocked == organization.public_visibility_blocked:
        return False
    Organization.objects.filter(pk=organization.pk).update(
        active_restriction_measures=summary, public_visibility_blocked=blocked,
    )
    organization.active_restriction_measures, organization.public_visibility_blocked = summary, blocked
    return True


# --- Validation --------------------------------------------------------------------------------------------------

def _field_error(field, message, code):
    return serializers.ValidationError({field: [ErrorDetail(message, code)]})


def _ensure_permission(actor, permission, message):
    if actor is None or not actor.is_active or not actor.has_perm(permission):
        raise ContextDenied(DENY_PERMISSION, message)


def _has_interest_conflict(actor, organization) -> bool:
    """Conflit d'intérêts : l'acteur est ou a été membre de l'organisation, ou l'a créée."""
    return organization.created_by_id == actor.pk or Membership.objects.filter(
        organization=organization, user_id=actor.pk,
    ).exists()


def _interest_conflict_error(operation):
    return OrganizationError(
        "Vous ne pouvez pas traiter une restriction sur une organisation dont vous êtes ou avez été membre, "
        "ou que vous avez créée.",
        'interest_conflict', status.HTTP_403_FORBIDDEN,
    )


def _refuse_on_interest_conflict(actor, organization, operation):
    """Refus d'abord, HORS transaction : la trace du refus ne doit pas être annulée avec lui."""
    if organization is not None and _has_interest_conflict(actor, organization):
        record_audit(
            actor, AUDIT_DENIED, target=organization, details=f"reason=interest_conflict; operation={operation}",
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        raise _interest_conflict_error(operation)


def is_lift_scoped(actor) -> bool:
    """Vrai si la permission de levée de cet acteur vient du seul groupe « Vérification » : il n'est ni superutilisateur ni
    membre du groupe « Administrateur » (les comptes qui tiennent la permission autrement gardent leur portée)."""
    if actor.is_superuser:
        return False
    names = set(actor.groups.filter(name__in=(VERIFICATION_GROUP, ADMINISTRATOR_GROUP)).values_list('name', flat=True))
    return VERIFICATION_GROUP in names and ADMINISTRATOR_GROUP not in names


def _ensure_lift_in_scope(actor, restriction):
    if is_lift_scoped(actor) and not (
        restriction.source_type == OrganizationRestriction.SOURCE_RESTORATION
        and restriction.category.code == RESTORATION_LIFT_CATEGORY
    ):
        raise ContextDenied(
            DENY_PERMISSION, "Vous ne pouvez lever que les restrictions de revérification posées après une restauration.",
        )


def _ensure_action_compatible(required_action, measures):
    blocked_by = ACTION_INCOMPATIBLE_MEASURES.get(required_action, frozenset())
    if blocked_by & set(measures):
        raise _field_error('required_action', "Action impossible sous cette mesure.", 'required_action_incompatible')


def is_action_realizable(required_action, measures) -> bool:
    """L'action requise reste réalisable sous cet ensemble de mesures (C1) : sert à la lecture, qui ne sert jamais une action
    devenue impossible (une mesure posée après coup)."""
    return not (ACTION_INCOMPATIBLE_MEASURES.get(required_action, frozenset()) & set(measures))


def _validate_text(field, value, max_length):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise _field_error(field, "Texte attendu.", 'invalid')
    value = value.strip()
    if len(value) > max_length:
        raise _field_error(field, f"Au plus {max_length} caractères.", 'too_long')
    return value


def _validate_future(field, value, now):
    if value is not None and value <= now:
        raise _field_error(field, "La date doit être dans le futur.", 'invalid_date')
    return value


def _validate_choice(field, value, choices, message):
    if value not in dict(choices):
        raise _field_error(field, message, 'invalid')
    return value


def _validate_datetime(field, value):
    if value is not None and not hasattr(value, 'tzinfo'):
        raise _field_error(field, "Date attendue.", 'invalid_date')
    return value


# --- Événements et visibilité -------------------------------------------------------------------------------------

def _publish_visibility(organization, was_suspended, was_blocked, actor):
    """Publie `identity.seller_context_status_changed` si la visibilité publique PEUT avoir changé, et renvoie la raison
    (ou `None`). `suspended` : la suspension totale devient effective (une seconde suspension ne change rien) ;
    `reactivated` : la dernière suspension tombe sur une organisation opérationnelle et visible ; `restricted` /
    `restriction_lifted` : masquage de visibilité (`PUBLIC_VISIBILITY_HIDDEN`) posé ou levé. Une organisation non
    opérationnelle (archivée, en fermeture) est non publique quoi qu'il arrive : rien à republier."""
    suspended = is_suspended(organization)
    blocked = organization.public_visibility_blocked
    if suspended and not was_suspended:
        reason = STATUS_REASON_SUSPENDED
    elif was_suspended and not suspended and _is_reactivated(organization) and not blocked:
        reason = STATUS_REASON_REACTIVATED
    elif blocked != was_blocked and lifecycle.is_operational(organization):
        reason = STATUS_REASON_RESTRICTED if blocked else STATUS_REASON_RESTRICTION_LIFTED
    else:
        return None
    _publish_status_change(organization, reason, actor)
    return reason


def _publish_restriction_change(organization, restriction, change, actor, visibility_reason=None):
    """`identity.organization_restriction_changed` (ADR 0011 §7) : UUID et codes seulement. Clé additive
    `suspension_event` : vrai quand l'événement de visibilité `suspended` ou `reactivated` part dans la même transaction
    (ses abonnés préviennent déjà toute l'équipe : l'abonné de restriction ne double pas la notification)."""
    publish_event(
        'identity.organization_restriction_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'organization_id': str(organization.pk), 'restriction_id': str(restriction.pk),
            'measure': restriction.measure, 'change': change, 'category_code': restriction.category.code,
            'actor_id': str(actor.pk) if actor is not None else None,
            'suspension_event': visibility_reason in (STATUS_REASON_SUSPENDED, STATUS_REASON_REACTIVATED),
        },
    )


# --- Pose --------------------------------------------------------------------------------------------------------

def _clean_new_restriction(
    measure, communicated_reason, disclosure, required_action, required_action_detail, appeal_mode, appeal_deadline,
    ends_at, source_type, internal_note, now, allowed_sources,
):
    """Validation commune de la pose (personnel ou système) : erreurs de champ."""
    if measure not in capabilities.MEASURES:
        raise _field_error('measure', "Mesure inconnue.", 'invalid_measure')
    if measure not in IMPOSABLE_MEASURES:
        raise _field_error('measure', "Cette mesure n'est pas encore disponible.", 'measure_unavailable')
    cleaned = {
        'disclosure': _validate_choice(
            'disclosure', disclosure or OrganizationRestriction.DISCLOSURE_STANDARD,
            OrganizationRestriction.DISCLOSURE_CHOICES, "Divulgation inconnue.",
        ),
        'appeal_mode': _validate_choice(
            'appeal_mode', appeal_mode or OrganizationRestriction.APPEAL_SUPPORT_REQUEST,
            OrganizationRestriction.APPEAL_CHOICES, "Recours inconnu.",
        ),
        'source_type': source_type or OrganizationRestriction.SOURCE_STAFF,
    }
    if cleaned['source_type'] not in allowed_sources:
        raise _field_error('source_type', "Origine inconnue.", 'invalid')
    cleaned['communicated_reason'] = _validate_text(
        'communicated_reason', communicated_reason, COMMUNICATED_REASON_MAX_LENGTH,
    )
    cleaned['required_action_detail'] = _validate_text(
        'required_action_detail', required_action_detail, REQUIRED_ACTION_DETAIL_MAX_LENGTH,
    )
    cleaned['internal_note'] = _validate_text('internal_note', internal_note, INTERNAL_NOTE_MAX_LENGTH)
    cleaned['ends_at'] = _validate_future('ends_at', _validate_datetime('ends_at', ends_at), now)
    cleaned['appeal_deadline'] = _validate_datetime('appeal_deadline', appeal_deadline)
    if required_action is not None:
        _validate_choice('required_action', required_action, OrganizationRestriction.ACTION_CHOICES,
                         "Action requise inconnue.")
    return cleaned


def _create_restriction(
    organization, actor, measure, category, cleaned, required_action, source_id, now,
) -> OrganizationRestriction:
    """Écriture commune sous verrou d'organisation : action requise (celle de la catégorie, ou le repli), compatibilité
    C1 avec les mesures en vigueur ET la nouvelle, création, résumé, audit, événements. Renvoie la restriction."""
    current = effective_measures(organization.pk, now)
    if required_action is None:
        required_action = category.default_required_action
        if required_action not in dict(OrganizationRestriction.ACTION_CHOICES) or (
            ACTION_INCOMPATIBLE_MEASURES.get(required_action, frozenset()) & (current | {measure})
        ):
            required_action = FALLBACK_REQUIRED_ACTION  # la catégorie ne propose jamais une action incompatible
    _ensure_action_compatible(required_action, current | {measure})

    was_suspended, was_blocked = is_suspended(organization), organization.public_visibility_blocked
    restriction = OrganizationRestriction.objects.create(
        organization=organization, measure=measure, category=category,
        communicated_reason=cleaned['communicated_reason'], disclosure=cleaned['disclosure'],
        required_action=required_action, required_action_detail=cleaned['required_action_detail'],
        appeal_mode=cleaned['appeal_mode'], appeal_deadline=cleaned['appeal_deadline'],
        status=OrganizationRestriction.STATUS_ACTIVE, starts_at=now, ends_at=cleaned['ends_at'],
        source_type=cleaned['source_type'], source_id=source_id, internal_note=cleaned['internal_note'],
        imposed_by=actor,
    )
    refresh_restriction_summary(organization, now)
    ends_at = cleaned['ends_at']
    record_audit(
        actor, AUDIT_IMPOSED, target=restriction,
        details=(
            f"organization={organization.pk}; measure={measure}; category={category.code}; "
            f"disclosure={cleaned['disclosure']}; source={cleaned['source_type']}; "
            f"ends_at={ends_at.isoformat() if ends_at else '-'}"
        ),
        context=(CONTEXT_ORGANIZATION, organization.pk),
    )
    visibility = _publish_visibility(organization, was_suspended, was_blocked, actor)
    _publish_restriction_change(organization, restriction, CHANGE_IMPOSED, actor, visibility)
    return restriction


def impose_restriction(
    actor, organization_id, measure, category_code, communicated_reason='', disclosure=None, required_action=None,
    required_action_detail='', appeal_mode=None, appeal_deadline=None, ends_at=None, source_type=None,
    source_id=None, internal_note='',
) -> OrganizationRestriction:
    """Pose d'une restriction par le personnel (permission `identity.impose_organizationrestriction`) : l'une des huit
    mesures (§4.2). Conflit d'intérêts : refus `403 interest_conflict`, tracé `ORG_RESTRICTION_DENIED` hors transaction.
    Mesure (liste fermée), catégorie ACTIVE, divulgation, action requise (compatible avec la mesure ET avec toute
    restriction effective de l'organisation, C1), recours et échéance validés (erreurs de champ). Plusieurs restrictions,
    même de même mesure, coexistent (Q17). Résumé recalculé ; audit `ORG_RESTRICTION_IMPOSED` ; événement
    `identity.organization_restriction_changed` (`imposed`) ; événement de visibilité `identity.seller_context_status_changed`
    quand la visibilité publique peut changer. L'auteur, le motif communiqué et la note interne ne sont ni dans l'audit ni
    dans les événements."""
    _ensure_permission(actor, IMPOSE_PERMISSION, "Vous n'avez pas le droit de restreindre une organisation.")
    now = timezone.now()
    cleaned = _clean_new_restriction(
        measure, communicated_reason, disclosure, required_action, required_action_detail, appeal_mode, appeal_deadline,
        ends_at, source_type, internal_note, now, STAFF_SOURCE_TYPES,
    )
    parsed_id = parse_uuid(organization_id)
    known = Organization.objects.filter(pk=parsed_id).first() if parsed_id is not None else None
    _refuse_on_interest_conflict(actor, known, 'impose')

    with transaction.atomic():
        organization = _lock_organization(organization_id)
        if organization.lifecycle_status == capabilities.LIFECYCLE_ERASED:
            raise OrganizationError("Cette organisation n'existe plus.", 'invalid_status')
        category = RestrictionCategory.objects.filter(code=category_code, is_active=True).first()
        if category is None:
            raise _field_error('category', "Catégorie inconnue ou retirée.", 'invalid_category')
        return _create_restriction(organization, actor, measure, category, cleaned, required_action, source_id, now)


def impose_system_restriction(organization, measure, category_code, source_type, source_id=None, required_action=None):
    """Restriction posée par le SYSTÈME (D6), appelée par `lifecycle` (gouvernance, B3) et `restoration` (revérification,
    B4), dans la transaction de l'appelant ou la sienne. Liste fermée d'origines : `governance` et `restoration` ; toute
    autre (échec de paiement, signal anti-abus, note : Q33) lève `ValueError`. Acteur nul. Idempotente : une restriction
    ACTIVE de même mesure, même origine et même source existe déjà -> elle est renvoyée, rien n'est écrit. Divulgation
    standard, aucun motif communiqué, action requise donnée par l'appelant (`REGULARIZE_GOVERNANCE` pour la gouvernance) ou, à
    défaut, celle de la catégorie (repli compatible). Renvoie la restriction."""
    if source_type not in SYSTEM_SOURCE_TYPES:
        raise ValueError(f"Origine système interdite : {source_type!r}")
    now = timezone.now()
    with transaction.atomic():
        locked = _lock_organization(organization.pk)
        existing = OrganizationRestriction.objects.filter(
            organization=locked, measure=measure, source_type=source_type, source_id=source_id,
            status=OrganizationRestriction.STATUS_ACTIVE,
        ).first()
        if existing is not None:
            return existing
        category = RestrictionCategory.objects.filter(code=category_code, is_active=True).first()
        if category is None:
            raise _field_error('category', "Catégorie inconnue ou retirée.", 'invalid_category')
        cleaned = _clean_new_restriction(
            measure, '', None, None, '', None, None, None, source_type, '', now, SYSTEM_SOURCE_TYPES,
        )
        restriction = _create_restriction(locked, None, measure, category, cleaned, required_action, source_id, now)
    # L'appelant garde une instance à jour (résumé dénormalisé).
    organization.active_restriction_measures = locked.active_restriction_measures
    organization.public_visibility_blocked = locked.public_visibility_blocked
    return restriction


# --- Modification ------------------------------------------------------------------------------------------------

def update_restriction_disclosure(actor, restriction_id, **fields) -> OrganizationRestriction:
    """Modifie ce qui est communiqué, l'action requise, le recours ou l'échéance d'une restriction EN VIGUEUR (permission
    `identity.impose_organizationrestriction`, même conflit d'intérêts que la pose). JAMAIS la mesure, la catégorie ni le
    périmètre : on lève et on repose (§5.2). `ends_at=None` retire l'échéance. L'action requise est recontrôlée contre les
    mesures effectives (C1). Audit `ORG_RESTRICTION_UPDATED` (NOMS de champs seulement) ; événement `updated` (les
    administrateurs sont prévenus, QU-2). Restriction inconnue ou close : 409 `invalid_status`."""
    _ensure_permission(actor, IMPOSE_PERMISSION, "Vous n'avez pas le droit de modifier une restriction.")
    unknown = sorted(set(fields) - set(UPDATABLE_FIELDS))
    if unknown:
        raise _field_error(unknown[0], "Ce champ ne se modifie pas : levez la restriction et posez-en une autre.", 'invalid')
    if not fields:
        raise serializers.ValidationError({'non_field_errors': [ErrorDetail("Aucune modification demandée.", 'empty')]})
    now = timezone.now()
    cleaned = {}
    if 'communicated_reason' in fields:
        cleaned['communicated_reason'] = _validate_text(
            'communicated_reason', fields['communicated_reason'], COMMUNICATED_REASON_MAX_LENGTH,
        )
    if 'required_action_detail' in fields:
        cleaned['required_action_detail'] = _validate_text(
            'required_action_detail', fields['required_action_detail'], REQUIRED_ACTION_DETAIL_MAX_LENGTH,
        )
    if 'disclosure' in fields:
        cleaned['disclosure'] = _validate_choice(
            'disclosure', fields['disclosure'], OrganizationRestriction.DISCLOSURE_CHOICES, "Divulgation inconnue.",
        )
    if 'appeal_mode' in fields:
        cleaned['appeal_mode'] = _validate_choice(
            'appeal_mode', fields['appeal_mode'], OrganizationRestriction.APPEAL_CHOICES, "Recours inconnu.",
        )
    if 'required_action' in fields:
        cleaned['required_action'] = _validate_choice(
            'required_action', fields['required_action'], OrganizationRestriction.ACTION_CHOICES,
            "Action requise inconnue.",
        )
    if 'appeal_deadline' in fields:
        cleaned['appeal_deadline'] = _validate_datetime('appeal_deadline', fields['appeal_deadline'])
    if 'ends_at' in fields:
        cleaned['ends_at'] = _validate_future('ends_at', _validate_datetime('ends_at', fields['ends_at']), now)

    parsed = parse_uuid(restriction_id)
    known = OrganizationRestriction.objects.select_related('organization').filter(pk=parsed).first() if parsed else None
    if known is None:
        raise OrganizationError("Cette restriction n'existe pas ou n'est plus en vigueur.", 'invalid_status')
    _refuse_on_interest_conflict(actor, known.organization, 'update')

    with transaction.atomic():
        organization = _lock_organization(known.organization_id)
        restriction = OrganizationRestriction.objects.select_related('category').filter(
            pk=known.pk, status=OrganizationRestriction.STATUS_ACTIVE,
        ).first()
        if restriction is None:
            raise OrganizationError("Cette restriction n'existe pas ou n'est plus en vigueur.", 'invalid_status')
        if 'required_action' in cleaned:
            _ensure_action_compatible(
                cleaned['required_action'], effective_measures(organization.pk, now) | {restriction.measure},
            )
        for name, value in cleaned.items():
            setattr(restriction, name, value)
        restriction.save(update_fields=[*cleaned, 'updated_at'])
        refresh_restriction_summary(organization, now)
        record_audit(
            actor, AUDIT_UPDATED, target=restriction,
            details=f"organization={organization.pk}; fields={','.join(sorted(cleaned))}",
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        _publish_restriction_change(organization, restriction, CHANGE_UPDATED, actor)
    return restriction


# --- Levée -------------------------------------------------------------------------------------------------------

def lift_restriction(actor, restriction_id, lift_reason) -> OrganizationRestriction:
    """Levée d'UNE restriction par le personnel (permission `identity.lift_organizationrestriction`) : lever l'une ne
    lève pas les autres (Q17). Même conflit d'intérêts que la pose. `ACTIVE -> LIFTED` par mise à jour conditionnelle
    (un seul gagnant) ; résumé recalculé ; audit `ORG_RESTRICTION_LIFTED` ; événement `lifted` ; événement de visibilité
    (`reactivated` quand la DERNIÈRE suspension totale tombe). Restriction inconnue ou déjà close : 409 `invalid_status`."""
    _ensure_permission(actor, LIFT_PERMISSION, "Vous n'avez pas le droit de lever une restriction.")
    if lift_reason not in STAFF_LIFT_REASONS:
        raise _field_error('lift_reason', "Motif de levée inconnu.", 'invalid')
    parsed = parse_uuid(restriction_id)
    known = (
        OrganizationRestriction.objects.select_related('organization', 'category').filter(pk=parsed).first()
        if parsed else None
    )
    if known is None:
        raise OrganizationError("Cette restriction n'existe pas ou n'est plus en vigueur.", 'invalid_status')
    _ensure_lift_in_scope(actor, known)
    _refuse_on_interest_conflict(actor, known.organization, 'lift')
    return _lift(known, actor, lift_reason)


def _lift(known, actor, lift_reason):
    """Levée sous verrou d'organisation (service interne : les contrôles d'acteur sont faits par l'appelant)."""
    with transaction.atomic():
        organization = _lock_organization(known.organization_id)
        was_suspended, was_blocked = is_suspended(organization), organization.public_visibility_blocked
        now = timezone.now()
        done = OrganizationRestriction.objects.filter(
            pk=known.pk, status=OrganizationRestriction.STATUS_ACTIVE,
        ).update(
            status=OrganizationRestriction.STATUS_LIFTED, lifted_by=actor, lifted_at=now, lift_reason=lift_reason,
            updated_at=now,
        )
        if not done:
            raise OrganizationError("Cette restriction n'existe pas ou n'est plus en vigueur.", 'invalid_status')
        refresh_restriction_summary(organization, now)
        restriction = OrganizationRestriction.objects.select_related('category').get(pk=known.pk)
        record_audit(
            actor, AUDIT_LIFTED, target=restriction,
            details=f"organization={organization.pk}; measure={restriction.measure}; reason={lift_reason}",
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        visibility = _publish_visibility(organization, was_suspended, was_blocked, actor)
        _publish_restriction_change(organization, restriction, CHANGE_LIFTED, actor, visibility)
    return restriction


def lift_system_restrictions(organization, source_type, lift_reason, source_id=None) -> int:
    """Lève les restrictions EN VIGUEUR d'une origine système (`governance` : gouvernance rétablie ; `restoration` :
    revérification faite), acteur nul. Interne : appelée par `lifecycle` (B3) et `restoration` (B4). Ne touche jamais une
    restriction posée par le personnel (`staff`, `report`). Une transaction par restriction ; renvoie le nombre levé."""
    if source_type not in SYSTEM_SOURCE_TYPES:
        raise ValueError(f"Origine système interdite : {source_type!r}")
    if lift_reason not in LIFT_REASONS:
        raise ValueError(f"Motif de levée inconnu : {lift_reason!r}")
    queryset = OrganizationRestriction.objects.filter(
        organization_id=organization.pk, source_type=source_type, status=OrganizationRestriction.STATUS_ACTIVE,
    )
    if source_id is not None:
        queryset = queryset.filter(source_id=source_id)
    lifted = 0
    for restriction in list(queryset.order_by('starts_at', 'pk')):
        try:
            _lift(restriction, None, lift_reason)
        except OrganizationError:
            continue  # levée concurrente : un seul gagnant
        lifted += 1
    if lifted:
        organization.refresh_from_db(fields=['active_restriction_measures', 'public_visibility_blocked'])
    return lifted


def lift_all_suspensions(actor, organization_id, lift_reason) -> int:
    """Lève toutes les suspensions totales en vigueur d'une organisation (action « Lever la suspension » de l'admin) :
    une transaction de service par restriction, mêmes contrôles que `lift_restriction`. Renvoie le nombre levé ;
    aucune suspension en vigueur : 409 `invalid_status`."""
    parsed = parse_uuid(organization_id)
    ids = list(OrganizationRestriction.objects.filter(
        organization_id=parsed, measure=capabilities.MEASURE_FULL_SUSPENSION,
        status=OrganizationRestriction.STATUS_ACTIVE,
    ).order_by('starts_at', 'pk').values_list('pk', flat=True)) if parsed is not None else []
    if not ids:
        raise OrganizationError("Cette organisation n'est pas suspendue.", 'invalid_status')
    for restriction_id in ids:
        lift_restriction(actor, restriction_id, lift_reason)
    return len(ids)


# --- Lecture par les membres -------------------------------------------------------------------------------------

RestrictionListing = namedtuple('RestrictionListing', ['queryset', 'measures', 'now'])


def _parse_history(value) -> bool:
    """Paramètre `?history=` : absent -> faux ; `true` ou `false` (casse libre) ; toute autre valeur : 400
    `invalid_filter`."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in ('true', 'false'):
        raise _field_error('history', "Valeur attendue : true ou false.", 'invalid_filter')
    return text == 'true'


def list_restrictions_for_members(actor, organization_id, history=None) -> RestrictionListing:
    """Restrictions d'une organisation pour ses administrateurs (`org.view_restrictions` : Administrateur principal,
    Administrateur ; ADR 0011 D4, contrat L1-17 §2.1). Permise sous suspension, en fermeture et en archivage (la garde
    d'état laisse passer cette capacité) ; compte restreint : `DENY_SECURITY` ; non-membre ou organisation inexistante :
    `DENY_RELATION` (pas d'oracle) ; autre rôle : `DENY_PERMISSION`. Par défaut les restrictions EFFECTIVES ; avec
    `history=true`, aussi les levées et échues (autre valeur : 400 `invalid_filter`, APRÈS les contrôles d'accès). Tri :
    effectives d'abord, puis `starts_at` décroissant, puis identifiant. Renvoie `(queryset à paginer, mesures effectives,
    instant)` : ni note interne, ni auteur, ni origine ne sortent d'ici (la présentation est une liste blanche,
    `views_organizations.serialize_restriction`)."""
    parsed = parse_uuid(organization_id)
    organization = Organization.objects.filter(pk=parsed).first() if parsed is not None else None
    if organization is None:
        raise ContextDenied(DENY_RELATION, "Vous n'êtes pas membre de cette organisation.")
    _authorize_member(actor, organization, 'org.view_restrictions')
    include_history = _parse_history(history)
    now = timezone.now()
    queryset = OrganizationRestriction.objects.filter(organization=organization).select_related('category')
    if not include_history:
        queryset = queryset.filter(_effective_q(now))
    queryset = queryset.annotate(
        effective_rank=Case(
            When(_effective_q(now), then=Value(0)), default=Value(1), output_field=IntegerField(),
        ),
    ).order_by('effective_rank', '-starts_at', 'pk')
    return RestrictionListing(queryset, effective_measures(organization.pk, now), now)


def presented_status(restriction, now) -> str:
    """Statut présenté : une restriction ACTIVE dont l'échéance est passée est `EXPIRED` avant même le passage du cron."""
    if (
        restriction.status == OrganizationRestriction.STATUS_ACTIVE
        and restriction.ends_at is not None and restriction.ends_at <= now
    ):
        return OrganizationRestriction.STATUS_EXPIRED
    return restriction.status


# --- Tâches planifiées -------------------------------------------------------------------------------------------

def expire_organization_restrictions(now=None) -> int:
    """Restrictions `ACTIVE` dont `ends_at` est atteint -> `EXPIRED` (mise à jour conditionnelle : une levée
    concurrente gagne ou perd entièrement), une transaction et une trace `ORG_RESTRICTION_EXPIRED` (acteur nul) par
    restriction, résumé recalculé, événement `expired` et événement de visibilité si elle change. Idempotente. Renvoie
    leur nombre."""
    now = now or timezone.now()
    expired = 0
    due = list(OrganizationRestriction.objects.filter(
        status=OrganizationRestriction.STATUS_ACTIVE, ends_at__isnull=False, ends_at__lte=now,
    ).order_by('ends_at', 'pk').values_list('pk', 'organization_id'))
    for restriction_id, organization_id in due:
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            was_suspended, was_blocked = is_suspended(organization), organization.public_visibility_blocked
            done = OrganizationRestriction.objects.filter(
                pk=restriction_id, status=OrganizationRestriction.STATUS_ACTIVE,
            ).update(status=OrganizationRestriction.STATUS_EXPIRED, lift_reason='expired', updated_at=now)
            if not done:
                continue
            refresh_restriction_summary(organization, now)
            restriction = OrganizationRestriction.objects.select_related('category').get(pk=restriction_id)
            record_audit(
                None, AUDIT_EXPIRED, target=restriction,
                details=f"organization={organization.pk}; measure={restriction.measure}; reason=expired",
                context=(CONTEXT_ORGANIZATION, organization.pk),
            )
            visibility = _publish_visibility(organization, was_suspended, was_blocked, None)
            _publish_restriction_change(organization, restriction, CHANGE_EXPIRED, None, visibility)
            expired += 1
    return expired


def sync_restriction_summaries(now=None) -> int:
    """Filet : recalcule le résumé dénormalisé des organisations qui portent une restriction ou un résumé non vide
    (écart après une échéance, une écriture directe en base). Chaque correction : verrou, recalcul, événement de
    visibilité si elle change. Idempotente. Renvoie le nombre de résumés corrigés."""
    now = now or timezone.now()
    candidates = set(OrganizationRestriction.objects.filter(
        status=OrganizationRestriction.STATUS_ACTIVE,
    ).values_list('organization_id', flat=True))
    candidates |= set(
        Organization.objects.exclude(active_restriction_measures='').values_list('pk', flat=True)
    ) | set(Organization.objects.filter(public_visibility_blocked=True).values_list('pk', flat=True))
    corrected = 0
    for organization_id in sorted(candidates, key=str):
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            was_suspended, was_blocked = is_suspended(organization), organization.public_visibility_blocked
            if not refresh_restriction_summary(organization, now):
                continue
            corrected += 1
            _publish_visibility(organization, was_suspended, was_blocked, None)
    return corrected

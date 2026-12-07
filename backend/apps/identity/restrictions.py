"""Restrictions d'organisation : pose, levée, expiration, résumé dénormalisé (L1-17-B1 ; ADR 0011 D3, D4, D6, §4.4, §5.2,
§6.2, §8).

B1 livre la SUSPENSION TOTALE (`FULL_SUSPENSION`) ; les sept mesures ciblées s'ajoutent en L1-19-B2 (liste
`IMPOSABLE_MEASURES`). Règles communes (ADR 0008 §5, ADR 0010 §6) : `transaction.atomic()` ; `_lock_organization` en
premier ; audit synchrone ; événement outbox dans la même transaction. Les `details` d'audit et les charges utiles ne
contiennent que des UUID et des codes : JAMAIS le motif communiqué, la note interne, le nom de l'organisation (règle 10).
Aucun service ne reçoit de plan, de prix ni de droit commercial (règle 2) : aucune restriction n'est levée par un
achat, une nomination ou un changement d'administrateur principal (Q17).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ErrorDetail

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_PERMISSION, ContextDenied
from apps.common.utils import parse_uuid
from apps.moderation.services import record_audit

from . import capabilities, lifecycle
from .models import Membership, Organization, OrganizationRestriction, RestrictionCategory
from .organizations import (
    OrganizationError, STATUS_REASON_REACTIVATED, STATUS_REASON_SUSPENDED, _lock_organization, _publish_status_change,
)

IMPOSE_PERMISSION = 'identity.impose_organizationrestriction'
LIFT_PERMISSION = 'identity.lift_organizationrestriction'

# Mesures que le personnel peut poser. B1 : suspension totale seule ; L1-19-B2 étendra ce tuple en même temps que les
# effets des mesures ciblées (une mesure sans effet testé ne se pose jamais).
IMPOSABLE_MEASURES = (capabilities.MEASURE_FULL_SUSPENSION,)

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

AUDIT_IMPOSED = 'ORG_RESTRICTION_IMPOSED'
AUDIT_LIFTED = 'ORG_RESTRICTION_LIFTED'
AUDIT_EXPIRED = 'ORG_RESTRICTION_EXPIRED'
AUDIT_DENIED = 'ORG_RESTRICTION_DENIED'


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


def _ensure_action_compatible(required_action, measures):
    blocked_by = ACTION_INCOMPATIBLE_MEASURES.get(required_action, frozenset())
    if blocked_by & set(measures):
        raise _field_error('required_action', "Action impossible sous cette mesure.", 'required_action_incompatible')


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


# --- Pose --------------------------------------------------------------------------------------------------------

def impose_restriction(
    actor, organization_id, measure, category_code, communicated_reason='', disclosure=None, required_action=None,
    required_action_detail='', appeal_mode=None, appeal_deadline=None, ends_at=None, source_type=None,
    source_id=None, internal_note='',
) -> OrganizationRestriction:
    """Pose d'une restriction par le personnel (permission `identity.impose_organizationrestriction`). Conflit
    d'intérêts : refus `403 interest_conflict`, tracé `ORG_RESTRICTION_DENIED` hors transaction. Mesure (liste fermée et
    posable), catégorie ACTIVE, divulgation, action requise (compatible avec la mesure ET avec toute restriction effective
    de l'organisation, C1), recours et échéance validés (erreurs de champ). Plusieurs restrictions, même de même mesure,
    coexistent (Q17). Résumé recalculé ; audit `ORG_RESTRICTION_IMPOSED` ; événement de visibilité
    `identity.seller_context_status_changed` (`suspended`) à la PREMIÈRE suspension totale effective seulement.
    L'auteur, le motif communiqué et la note interne ne sont ni dans l'audit ni dans l'événement."""
    _ensure_permission(actor, IMPOSE_PERMISSION, "Vous n'avez pas le droit de restreindre une organisation.")
    now = timezone.now()
    if measure not in capabilities.MEASURES:
        raise _field_error('measure', "Mesure inconnue.", 'invalid_measure')
    if measure not in IMPOSABLE_MEASURES:
        raise _field_error('measure', "Cette mesure n'est pas encore disponible.", 'measure_unavailable')
    disclosure = disclosure or OrganizationRestriction.DISCLOSURE_STANDARD
    if disclosure not in dict(OrganizationRestriction.DISCLOSURE_CHOICES):
        raise _field_error('disclosure', "Divulgation inconnue.", 'invalid')
    appeal_mode = appeal_mode or OrganizationRestriction.APPEAL_SUPPORT_REQUEST
    if appeal_mode not in dict(OrganizationRestriction.APPEAL_CHOICES):
        raise _field_error('appeal_mode', "Recours inconnu.", 'invalid')
    source_type = source_type or OrganizationRestriction.SOURCE_STAFF
    if source_type not in (OrganizationRestriction.SOURCE_STAFF, OrganizationRestriction.SOURCE_REPORT):
        # Les origines système (`governance`, `restoration`) passent par des interfaces internes (D6) ; `legacy_status`
        # n'est écrite que par la migration.
        raise _field_error('source_type', "Origine inconnue.", 'invalid')
    reason = _validate_text('communicated_reason', communicated_reason, COMMUNICATED_REASON_MAX_LENGTH)
    detail = _validate_text('required_action_detail', required_action_detail, REQUIRED_ACTION_DETAIL_MAX_LENGTH)
    note = _validate_text('internal_note', internal_note, INTERNAL_NOTE_MAX_LENGTH)
    _validate_future('ends_at', ends_at, now)
    if required_action is not None and required_action not in dict(OrganizationRestriction.ACTION_CHOICES):
        raise _field_error('required_action', "Action requise inconnue.", 'invalid')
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
        current = effective_measures(organization.pk, now)
        if required_action is None:
            required_action = category.default_required_action
            if required_action not in dict(OrganizationRestriction.ACTION_CHOICES) or (
                ACTION_INCOMPATIBLE_MEASURES.get(required_action, frozenset()) & (current | {measure})
            ):
                required_action = FALLBACK_REQUIRED_ACTION  # la catégorie ne propose jamais une action incompatible
        _ensure_action_compatible(required_action, current | {measure})

        was_suspended = capabilities.MEASURE_FULL_SUSPENSION in current
        restriction = OrganizationRestriction.objects.create(
            organization=organization, measure=measure, category=category, communicated_reason=reason,
            disclosure=disclosure, required_action=required_action, required_action_detail=detail,
            appeal_mode=appeal_mode, appeal_deadline=appeal_deadline, status=OrganizationRestriction.STATUS_ACTIVE,
            starts_at=now, ends_at=ends_at, source_type=source_type, source_id=source_id, internal_note=note,
            imposed_by=actor,
        )
        refresh_restriction_summary(organization, now)
        record_audit(
            actor, AUDIT_IMPOSED, target=restriction,
            details=(
                f"organization={organization.pk}; measure={measure}; category={category.code}; "
                f"disclosure={disclosure}; source={source_type}; ends_at={ends_at.isoformat() if ends_at else '-'}"
            ),
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        if is_suspended(organization) and not was_suspended:
            _publish_status_change(organization, STATUS_REASON_SUSPENDED, actor)
    return restriction


# --- Levée -------------------------------------------------------------------------------------------------------

def lift_restriction(actor, restriction_id, lift_reason) -> OrganizationRestriction:
    """Levée d'UNE restriction par le personnel (permission `identity.lift_organizationrestriction`) : lever l'une ne
    lève pas les autres (Q17). Même conflit d'intérêts que la pose. `ACTIVE -> LIFTED` par mise à jour conditionnelle
    (un seul gagnant) ; résumé recalculé ; audit `ORG_RESTRICTION_LIFTED` ; événement de visibilité `reactivated` quand
    la DERNIÈRE suspension totale tombe. Restriction inconnue ou déjà close : 409 `invalid_status`."""
    _ensure_permission(actor, LIFT_PERMISSION, "Vous n'avez pas le droit de lever une restriction.")
    if lift_reason not in STAFF_LIFT_REASONS:
        raise _field_error('lift_reason', "Motif de levée inconnu.", 'invalid')
    parsed = parse_uuid(restriction_id)
    known = OrganizationRestriction.objects.select_related('organization').filter(pk=parsed).first() if parsed else None
    if known is None:
        raise OrganizationError("Cette restriction n'existe pas ou n'est plus en vigueur.", 'invalid_status')
    _refuse_on_interest_conflict(actor, known.organization, 'lift')

    with transaction.atomic():
        organization = _lock_organization(known.organization_id)
        was_suspended = is_suspended(organization)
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
        record_audit(
            actor, AUDIT_LIFTED, target=known,
            details=f"organization={organization.pk}; measure={known.measure}; reason={lift_reason}",
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        if was_suspended and _is_reactivated(organization):
            _publish_status_change(organization, STATUS_REASON_REACTIVATED, actor)
    known.refresh_from_db()
    return known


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


# --- Tâches planifiées -------------------------------------------------------------------------------------------

def expire_organization_restrictions(now=None) -> int:
    """Restrictions `ACTIVE` dont `ends_at` est atteint -> `EXPIRED` (mise à jour conditionnelle : une levée
    concurrente gagne ou perd entièrement), une transaction et une trace `ORG_RESTRICTION_EXPIRED` (acteur nul) par
    restriction, résumé recalculé, événement de visibilité `reactivated` si la dernière suspension totale tombe.
    Idempotente. Renvoie leur nombre."""
    now = now or timezone.now()
    expired = 0
    due = list(OrganizationRestriction.objects.filter(
        status=OrganizationRestriction.STATUS_ACTIVE, ends_at__isnull=False, ends_at__lte=now,
    ).order_by('ends_at', 'pk').values_list('pk', 'organization_id'))
    for restriction_id, organization_id in due:
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            was_suspended = is_suspended(organization)
            done = OrganizationRestriction.objects.filter(
                pk=restriction_id, status=OrganizationRestriction.STATUS_ACTIVE,
            ).update(status=OrganizationRestriction.STATUS_EXPIRED, lift_reason='expired', updated_at=now)
            if not done:
                continue
            refresh_restriction_summary(organization, now)
            restriction = OrganizationRestriction.objects.get(pk=restriction_id)
            record_audit(
                None, AUDIT_EXPIRED, target=restriction,
                details=f"organization={organization.pk}; measure={restriction.measure}; reason=expired",
                context=(CONTEXT_ORGANIZATION, organization.pk),
            )
            if was_suspended and _is_reactivated(organization):
                _publish_status_change(organization, STATUS_REASON_REACTIVATED, None)
            expired += 1
    return expired


def sync_restriction_summaries(now=None) -> int:
    """Filet : recalcule le résumé dénormalisé des organisations qui portent une restriction ou un résumé non vide
    (écart après une échéance, une écriture directe en base). Chaque correction : verrou, recalcul, événement de
    visibilité si la suspension change. Idempotente. Renvoie le nombre de résumés corrigés."""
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
            was_suspended = is_suspended(organization)
            if not refresh_restriction_summary(organization, now):
                continue
            corrected += 1
            now_suspended = is_suspended(organization)
            if was_suspended != now_suspended and (now_suspended or _is_reactivated(organization)):
                _publish_status_change(
                    organization, STATUS_REASON_SUSPENDED if now_suspended else STATUS_REASON_REACTIVATED, None,
                )
    return corrected

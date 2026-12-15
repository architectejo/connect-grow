"""Restauration d'une organisation archivée (L1-17-B4 ; ADR 0011 D5, D6 b, §4.6, §5.3, §6.6, §9).

Une organisation `ARCHIVED` ne revient jamais par une action de ses membres : le personnel enregistre une demande
(`record_restoration_request`), prépare les contrôles (`complete_restoration_checks`), puis une AUTRE personne décide
(`decide_restoration`). Double contrôle : `decided_by` n'est ni `prepared_by` ni `recorded_by` (`403 four_eyes_required`),
et aucune de ces personnes n'est membre, ancienne membre, créatrice ni demandeuse de l'organisation (`403
interest_conflict`, refus journalisé hors transaction). `ERASED` : restauration impossible (`409 restoration_impossible`).

La restauration rouvre le MÊME objet (`ARCHIVED -> ACTIVE`, historique conservé) et ne lève AUCUNE restriction (D2). Par
défaut elle exige une revérification (D6 b, règle 3 : la vérification ne s'achète pas et ne se présume pas) : une
restriction système `PUBLIC_VISIBILITY_HIDDEN` (origine `restoration`, catégorie `verification_identity`) rend
l'organisation non publique jusqu'à sa levée par le personnel, et le numéro de contact de l'organisation est remis à
« non vérifié » (l'organisation refait la vérification par code). La gouvernance est revérifiée (ADR 0010).

Règles communes (ADR 0008 §5, ADR 0010 §6) : `transaction.atomic()` ; `_lock_organization` en premier, puis la demande ;
autorisation recalculée sous verrou ; audit synchrone ; événement outbox dans la même transaction. Les `details` d'audit et
les charges utiles ne contiennent que des UUID et des codes : JAMAIS la note interne, la référence de dossier, un nom ni une
donnée personnelle (règle 10). Aucun service ne reçoit de plan ni de prix (règle 2).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module. Il importe
`lifecycle_ops` (transition complète) ; `lifecycle_ops` n'importe `restoration` que localement (étape 4 de la commande).
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_PERMISSION, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.utils import parse_uuid
from apps.moderation.services import audit_actor_ids, record_audit
from apps.platform_core.services import publish_event

from . import capabilities, lifecycle, lifecycle_ops
from .governance import DECISION_APPROVE, DECISION_REJECT, DECISIONS, _staff_interest_conflict
from .models import ContactPoint, KycDocument, Organization, OrganizationRestorationRequest, OrganizationRestriction, User
from .organizations import (
    STATE_CAUSE_RESTORATION, STATUS_REASON_RESTORED, OrganizationError, _lock_organization, get_identity_settings,
    refresh_primary_admin_state,
)
from .restrictions import ADMINISTRATOR_GROUP, VERIFICATION_GROUP, impose_system_restriction

Request = OrganizationRestorationRequest

PREPARE_PERMISSION = 'identity.prepare_organizationrestorationrequest'
DECIDE_PERMISSION = 'identity.decide_organizationrestorationrequest'

GROUNDS = tuple(value for value, _ in Request.GROUND_CHOICES)
REJECT_REASONS = (
    Request.DECISION_AUTHORITY_NOT_ESTABLISHED, Request.DECISION_DATA_UNAVAILABLE, Request.DECISION_RESTRICTION_PREVENTS,
    Request.DECISION_NEW_ENTITY_REQUIRED, Request.DECISION_OTHER,
)
# Noms des contrôles de Q34, dans l'ordre de `Request.CHECK_FIELDS`.
CHECK_NAMES = ('data_available', 'organization_identity', 'representative_authority', 'restrictions_reviewed')

SUPPORT_CASE_REF_MAX_LENGTH = 64
INTERNAL_NOTE_MAX_LENGTH = 2000

# Restriction de revérification (D6 b).
REVERIFICATION_CATEGORY = 'verification_identity'
RESTORATION_REVOKED_REASON = "L'organisation a été restaurée : cette pièce doit être déposée de nouveau pour la revérification."

AUDIT_REQUESTED = 'ORG_RESTORATION_REQUESTED'
AUDIT_PREPARED = 'ORG_RESTORATION_PREPARED'
AUDIT_REJECTED = 'ORG_RESTORATION_REJECTED'
AUDIT_CANCELLED = 'ORG_RESTORATION_CANCELLED'
AUDIT_VOIDED = 'ORG_RESTORATION_VOIDED'
AUDIT_DENIED = 'ORG_RESTORATION_DENIED'
AUDIT_RESTORED = 'ORG_RESTORED'

EVENT_TYPE = 'identity.organization_restoration_changed'
CHANGE_RECORDED = 'recorded'
CHANGE_READY = 'ready'
CHANGE_COMPLETED = 'completed'
CHANGE_REJECTED = 'rejected'
CHANGE_CANCELLED = 'cancelled'
CHANGE_VOIDED = 'voided'


# --- Erreurs ------------------------------------------------------------------------------------------------------

def _coded(message, code, http_status=status.HTTP_409_CONFLICT):
    return CodedAPIException(message, code, http_status)


def _not_found_error():
    return _coded("Cette demande de restauration n'existe pas.", 'restoration_not_found', status.HTTP_404_NOT_FOUND)


def _not_pending_error():
    return _coded("Cette demande de restauration n'est plus en cours.", 'restoration_request_not_pending')


def _four_eyes_error():
    return _coded(
        "La personne qui décide ne peut pas être celle qui a enregistré ou préparé la demande.", 'four_eyes_required',
        status.HTTP_403_FORBIDDEN,
    )


def _interest_conflict_error():
    return OrganizationError(
        "Vous ne pouvez pas traiter une restauration pour une organisation dont vous êtes ou avez été membre, que vous "
        "avez créée, ou pour une demande qui vous concerne.",
        'interest_conflict', status.HTTP_403_FORBIDDEN,
    )


def _field_error(field, message):
    return serializers.ValidationError({field: [message]})


class _InterestConflict(Exception):
    """Conflit d'intérêts découvert SOUS VERROU : levée dans la transaction (rien n'est écrit), journalisée puis traduite
    en refus à l'extérieur (même réponse que le premier contrôle)."""


class _FourEyes(Exception):
    """Double contrôle violé, relu sous verrou (même traitement que `_InterestConflict`)."""


# --- Autorisation -------------------------------------------------------------------------------------------------

def _ensure_staff(staff, permission, group, message):
    """Compte du personnel actif détenteur de la permission. Un superutilisateur n'a PAS d'exception : il doit appartenir
    explicitement au groupe de la fonction (séparation des fonctions, ADR 0010 revue S4)."""
    if staff is None or not staff.is_authenticated or not staff.is_active or not staff.has_perm(permission):
        raise ContextDenied(DENY_PERMISSION, message)
    if staff.is_superuser and not staff.groups.filter(name=group).exists():
        raise ContextDenied(DENY_PERMISSION, message)


def _ensure_prepare(staff):
    _ensure_staff(
        staff, PREPARE_PERMISSION, VERIFICATION_GROUP, "Vous n'avez pas le droit de traiter une demande de restauration.",
    )


def _ensure_decide(staff):
    _ensure_staff(
        staff, DECIDE_PERMISSION, ADMINISTRATOR_GROUP, "Vous n'avez pas le droit de décider d'une restauration.",
    )


def _has_conflict(staff, organization_id, requester_id) -> bool:
    """Ni créateur, ni membre actuel ou ancien, ni en attente de confirmation, ni demandeur de la restauration."""
    return _staff_interest_conflict(staff, organization_id, requester_id)


def _deny(staff, organization_id, request, reason, operation):
    """Refus journalisé HORS transaction (la trace ne doit pas être annulée avec le refus) ; renvoie l'erreur à lever."""
    record_audit(
        staff, AUDIT_DENIED, target=request if request is not None else Organization(pk=organization_id),
        details=f"organization={organization_id}; reason={reason}; operation={operation}",
        context=(CONTEXT_ORGANIZATION, organization_id),
    )
    return _four_eyes_error() if reason == 'four_eyes_required' else _interest_conflict_error()


def _violates_four_eyes(staff, request) -> bool:
    """Ni l'enregistreur, ni le dernier préparateur, ni AUCUN des préparateurs successifs (journal d'audit : une nouvelle
    préparation remplace `prepared_by`, l'historique reste dans `ORG_RESTORATION_PREPARED`)."""
    if staff.pk in {request.prepared_by_id, request.recorded_by_id}:
        return True
    return staff.pk in audit_actor_ids(AUDIT_PREPARED, request.pk)


# --- Validation ---------------------------------------------------------------------------------------------------

def _clean_text(field, value, max_length):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise _field_error(field, "Texte attendu.")
    value = value.strip()
    if len(value) > max_length:
        raise _field_error(field, f"Au plus {max_length} caractères.")
    return value


def _clean_checks(checks) -> dict:
    """`{champ: bool}` depuis `checks` (noms de `CHECK_NAMES`, valeurs booléennes strictes ; un nom absent n'est pas modifié)."""
    if not isinstance(checks, dict) or not checks:
        raise _field_error('checks', "Indiquez les contrôles effectués.")
    unknown = set(checks) - set(CHECK_NAMES)
    if unknown:
        raise _field_error('checks', "Contrôle inconnu.")
    if any(not isinstance(value, bool) for value in checks.values()):
        raise _field_error('checks', "Chaque contrôle est vrai ou faux.")
    return {f'check_{name}': value for name, value in checks.items()}


def _is_expired(request, now) -> bool:
    ttl = get_identity_settings().restoration_request_ttl_days
    return request.created_at + timedelta(days=ttl) <= now


def _all_checks(request) -> bool:
    return all(getattr(request, field) for field in Request.CHECK_FIELDS)


# --- Événement et lecture -----------------------------------------------------------------------------------------

def _publish(organization, request, change, actor, **extra):
    """`identity.organization_restoration_changed` (ADR 0011 §7) : UUID et codes seulement."""
    publish_event(
        'identity.organization_restoration_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'organization_id': str(organization.pk), 'request_id': str(request.pk), 'change': change,
            'requester_id': str(request.requester_id) if request.requester_id else None,
            'actor_id': str(actor.pk) if actor is not None else None, **extra,
        },
    )


def _audit(actor, action, organization, request, **extra):
    details = f"organization={organization.pk}; request={request.pk}"
    for key, value in extra.items():
        details += f"; {key}={value}"
    record_audit(actor, action, target=request, details=details, context=(CONTEXT_ORGANIZATION, organization.pk))


def _known_request(request_id):
    parsed = parse_uuid(request_id)
    known = Request.objects.select_related('organization').filter(pk=parsed).first() if parsed is not None else None
    if known is None:
        raise _not_found_error()
    return known


def _lock_request(request_id) -> Request:
    return Request.objects.select_for_update().get(pk=request_id)


def _reload(request_id) -> Request:
    return Request.objects.select_related('organization').get(pk=request_id)


def _close_request(request, new_status, now, **fields) -> bool:
    """Clôture conditionnelle d'une demande ouverte (un seul gagnant). Renvoie vrai si cette requête l'a clôturée."""
    done = Request.objects.filter(pk=request.pk, status__in=Request.OPEN_STATUSES).update(
        status=new_status, updated_at=now, **fields,
    )
    if done:
        request.status = new_status
        for name, value in fields.items():
            setattr(request, name, value)
    return bool(done)


def _void_unavailable(organization, request, now):
    """Organisation plus archivée : la demande est `VOID` (conservée, la transaction est validée par l'appelant)."""
    if _close_request(
        request, Request.STATUS_VOID, now, decision_reason=Request.DECISION_ORGANIZATION_UNAVAILABLE, decided_at=now,
    ):
        _audit(None, AUDIT_VOIDED, organization, request, reason=Request.DECISION_ORGANIZATION_UNAVAILABLE)
        _publish(organization, request, CHANGE_VOIDED, None)


def _unavailable_error(organization):
    if organization.lifecycle_status == capabilities.LIFECYCLE_ERASED:
        return _coded("Cette organisation a été effacée : elle ne peut pas être restaurée.", 'restoration_impossible')
    return _coded("Cette organisation n'est pas archivée.", 'restoration_not_applicable')


# --- Enregistrement -----------------------------------------------------------------------------------------------

def record_restoration_request(
    staff, organization_id, requester_id, ground, support_case_ref='', internal_note='',
) -> Request:
    """Enregistre une demande de restauration reçue par l'aide (permission `prepare_organizationrestorationrequest`,
    groupe « Vérification »). `requester_id` : compte demandeur (facultatif : un représentant peut ne pas avoir de compte).
    Motif codé fermé. Conflit d'intérêts (créateur, membre ou ancien membre, demandeur) : `403 interest_conflict`, refus
    journalisé. Organisation `ARCHIVED` seulement (`ERASED` : `409 restoration_impossible` ; autre état : `409
    restoration_not_applicable`) ; une seule demande ouverte par organisation (`409 restoration_already_open`). Audit
    `ORG_RESTORATION_REQUESTED` ; événement `recorded`."""
    _ensure_prepare(staff)
    if ground not in GROUNDS:
        raise _field_error('ground', "Choisissez un motif de demande valide.")
    support_case_ref = _clean_text('support_case_ref', support_case_ref, SUPPORT_CASE_REF_MAX_LENGTH)
    internal_note = _clean_text('internal_note', internal_note, INTERNAL_NOTE_MAX_LENGTH)
    requester = None
    if requester_id is not None:
        parsed_requester = parse_uuid(requester_id)
        requester = User.objects.filter(pk=parsed_requester).first() if parsed_requester is not None else None
        if requester is None:
            raise _field_error('requester_id', "Ce compte demandeur est inconnu.")
    requester_pk = requester.pk if requester else None

    parsed = parse_uuid(organization_id)
    known = Organization.objects.filter(pk=parsed).first() if parsed is not None else None
    if known is not None and _has_conflict(staff, known.pk, requester_pk):
        raise _deny(staff, known.pk, None, 'interest_conflict', 'record')
    try:
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            if _has_conflict(staff, organization.pk, requester_pk):
                raise _InterestConflict()
            if organization.lifecycle_status != capabilities.LIFECYCLE_ARCHIVED:
                raise _unavailable_error(organization)
            if Request.objects.filter(organization=organization, status__in=Request.OPEN_STATUSES).exists():
                raise _coded("Une demande de restauration est déjà ouverte pour cette organisation.",
                             'restoration_already_open')
            request = Request.objects.create(
                organization=organization, requester=requester, channel=Request.CHANNEL_SUPPORT,
                support_case_ref=support_case_ref, ground=ground, archived_reason=organization.lifecycle_reason or '',
                status=Request.STATUS_OPEN, recorded_by=staff, internal_note=internal_note,
            )
            _audit(staff, AUDIT_REQUESTED, organization, request, ground=ground, channel=request.channel)
            _publish(organization, request, CHANGE_RECORDED, staff)
    except _InterestConflict:
        raise _deny(staff, known.pk if known else organization_id, None, 'interest_conflict', 'record')
    return request


# --- Préparation des contrôles ------------------------------------------------------------------------------------

def complete_restoration_checks(
    staff, request_id, checks, reverification_required=True, internal_note=None,
) -> Request:
    """Consigne les contrôles de Q34 (`checks` : `data_available`, `organization_identity`, `representative_authority`,
    `restrictions_reviewed`, booléens ; un nom absent garde sa valeur). Permission `prepare_organizationrestorationrequest`.
    Les QUATRE vrais : `READY_FOR_DECISION`, `prepared_by` et `prepared_at` posés ; sinon la demande reste (ou redevient)
    `OPEN`. `reverification_required` (défaut vrai, D6 b) ne se décoche qu'avec une note interne qui en donne la raison
    (`internal_note`, personnel seul). Conflit d'intérêts : `403 interest_conflict`, refus journalisé. Demande close ou
    échue : `409 restoration_request_not_pending` ; organisation plus archivée : demande `VOID` et `409`."""
    _ensure_prepare(staff)
    changes = _clean_checks(checks)
    if not isinstance(reverification_required, bool):
        raise _field_error('reverification_required', "Valeur vraie ou fausse attendue.")
    if internal_note is not None:
        internal_note = _clean_text('internal_note', internal_note, INTERNAL_NOTE_MAX_LENGTH)
    known = _known_request(request_id)
    if _has_conflict(staff, known.organization_id, known.requester_id):
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'prepare')
    unavailable = None
    try:
        with transaction.atomic():
            organization = _lock_organization(known.organization_id)
            request = _lock_request(known.pk)
            if _has_conflict(staff, organization.pk, request.requester_id):
                raise _InterestConflict()
            now = timezone.now()
            if request.status not in Request.OPEN_STATUSES or _is_expired(request, now):
                raise _not_pending_error()
            if organization.lifecycle_status != capabilities.LIFECYCLE_ARCHIVED:
                _void_unavailable(organization, request, now)
                unavailable = organization
            else:
                request = _apply_checks(staff, organization, request, changes, reverification_required, internal_note, now)
    except _InterestConflict:
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'prepare')
    if unavailable is not None:
        raise _unavailable_error(unavailable)
    return _reload(request.pk)


def _apply_checks(staff, organization, request, changes, reverification_required, internal_note, now) -> Request:
    """Écriture des contrôles sous verrous (organisation, puis demande)."""
    note = request.internal_note if internal_note is None else internal_note
    if not reverification_required and not note:
        raise _field_error(
            'internal_note', "Expliquez pourquoi la revérification n'est pas exigée (note interne).",
        )
    for name, value in changes.items():
        setattr(request, name, value)
    request.reverification_required, request.internal_note = reverification_required, note
    was_ready = request.status == Request.STATUS_READY
    ready = _all_checks(request)
    request.status = Request.STATUS_READY if ready else Request.STATUS_OPEN
    request.prepared_by, request.prepared_at = (staff, now) if ready else (None, None)
    done = Request.objects.filter(pk=request.pk, status__in=Request.OPEN_STATUSES).update(
        status=request.status, prepared_by=request.prepared_by, prepared_at=request.prepared_at,
        reverification_required=reverification_required, internal_note=note, updated_at=now,
        **changes,
    )
    if not done:
        raise _not_pending_error()
    _audit(
        staff, AUDIT_PREPARED, organization, request,
        checks=sum(1 for field in Request.CHECK_FIELDS if getattr(request, field)), ready=str(ready).lower(),
        reverification=str(reverification_required).lower(),
    )
    if ready and not was_ready:
        _publish(organization, request, CHANGE_READY, staff)
    return request


# --- Décision -----------------------------------------------------------------------------------------------------

def decide_restoration(staff, request_id, decision, decision_reason=None) -> Request:
    """Décision sur une demande (permission `decide_organizationrestorationrequest`, groupe « Administrateur »).
    DOUBLE CONTRÔLE : `staff` n'est ni `prepared_by` ni `recorded_by` (`403 four_eyes_required`), conflit d'intérêts
    refusé (`403 interest_conflict`) ; refus journalisés (`ORG_RESTORATION_DENIED`) hors transaction, aussi quand ils ne
    se révèlent que sous verrou. `APPROVE` : revalidation COMPLÈTE sous verrou (demande `READY_FOR_DECISION` non échue,
    organisation toujours `ARCHIVED`, quatre contrôles toujours vrais) puis `ARCHIVED -> ACTIVE` (`restored`) ; si
    `reverification_required` : restriction système `PUBLIC_VISIBILITY_HIDDEN` (origine `restoration`) et numéro de
    contact de l'organisation remis à non vérifié ; la gouvernance est revérifiée ; les restrictions existantes restent.
    `REJECT` (motif de `REJECT_REASONS`) : `REJECTED`. Organisation plus archivée : demande `VOID` et `409`."""
    _ensure_decide(staff)
    if decision not in DECISIONS:
        raise serializers.ValidationError({'decision': ["Décision inconnue : « APPROVE » ou « REJECT »."]})
    if decision == DECISION_APPROVE:
        if decision_reason not in (None, '', Request.DECISION_RESTORED):
            raise _field_error('decision_reason', "Motif inconnu.")
        decision_reason = Request.DECISION_RESTORED
    elif decision_reason not in REJECT_REASONS:
        raise _field_error('decision_reason', "Motif inconnu.")
    known = _known_request(request_id)
    if _violates_four_eyes(staff, known):
        raise _deny(staff, known.organization_id, known, 'four_eyes_required', 'decide')
    if _has_conflict(staff, known.organization_id, known.requester_id):
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'decide')
    unavailable = None
    try:
        with transaction.atomic():
            organization = _lock_organization(known.organization_id)
            request = _lock_request(known.pk)
            if _violates_four_eyes(staff, request):
                raise _FourEyes()
            if _has_conflict(staff, organization.pk, request.requester_id):
                raise _InterestConflict()
            now = timezone.now()
            if request.status not in Request.OPEN_STATUSES or _is_expired(request, now):
                raise _not_pending_error()
            if organization.lifecycle_status != capabilities.LIFECYCLE_ARCHIVED:
                _void_unavailable(organization, request, now)
                unavailable = organization
            elif decision == DECISION_REJECT:
                _reject(staff, organization, request, decision_reason, now)
            else:
                _approve(staff, organization, request, now)
    except _FourEyes:
        raise _deny(staff, known.organization_id, known, 'four_eyes_required', 'decide')
    except _InterestConflict:
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'decide')
    if unavailable is not None:
        raise _unavailable_error(unavailable)
    return _reload(known.pk)


def _reject(staff, organization, request, decision_reason, now):
    if not _close_request(
        request, Request.STATUS_REJECTED, now, decided_by=staff, decided_at=now, decision_reason=decision_reason,
    ):
        raise _not_pending_error()
    _audit(staff, AUDIT_REJECTED, organization, request, decision_reason=decision_reason)
    _publish(organization, request, CHANGE_REJECTED, staff)


def _approve(staff, organization, request, now):
    """Restauration sous verrous (organisation, demande) : revalidation, restriction de revérification, gouvernance,
    transition `ARCHIVED -> ACTIVE`. Ordre voulu : la restriction est posée AVANT la transition, afin que l'événement de
    visibilité de la restauration voie déjà l'organisation masquée (aucune publication, même brève)."""
    if request.status != Request.STATUS_READY or not _all_checks(request):
        raise _coded(
            "Les contrôles de la demande ne sont pas tous faits : elle n'est pas prête pour une décision.",
            'restoration_checks_incomplete',
        )
    reverify = request.reverification_required
    if reverify:
        impose_system_restriction(
            organization, capabilities.MEASURE_PUBLIC_VISIBILITY_HIDDEN, REVERIFICATION_CATEGORY,
            OrganizationRestriction.SOURCE_RESTORATION, source_id=request.pk,
        )
        ContactPoint.objects.filter(organization=organization).update(is_verified=False, verified_at=None)
        _reset_pieces(staff, organization, request, now)
    if not _close_request(
        request, Request.STATUS_COMPLETED, now, decided_by=staff, decided_at=now,
        decision_reason=Request.DECISION_RESTORED,
    ):
        raise _not_pending_error()
    _revalidate_governance(staff, organization, now)
    lifecycle_ops._transition(
        organization, capabilities.LIFECYCLE_ACTIVE, lifecycle.REASON_RESTORED, staff, AUDIT_RESTORED,
        f"request={request.pk}; ground={request.ground}; reverification={str(reverify).lower()}",
        STATUS_REASON_RESTORED, touch_activity=True, extra_payload={'request_id': str(request.pk)},
        request_id=request.pk,
    )
    _publish(organization, request, CHANGE_COMPLETED, staff, reverification_required=reverify)


def _reset_pieces(staff, organization, request, now) -> int:
    """Revérification exigée (règle 3, D6 b) : les pièces `VALIDE` d'avant l'archivage ne redonnent aucun badge à la levée de
    la restriction ; elles sont refusées (à redéposer), comme au changement de nom. Pièces `EN_ATTENTE` conservées."""
    stale = list(KycDocument.objects.select_for_update().filter(
        KycDocument.counting_q(), organization=organization, status=KycDocument.STATUS_VALIDE,
    ))
    for document in stale:
        record_audit(
            staff, 'KYC_REVOKED', target=document,
            details=(
                f"organization={organization.pk}; document_type={document.document_type}; "
                f"previous_status={document.status}; reason=restoration; request={request.pk}"
            ),
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        KycDocument.objects.filter(pk=document.pk).update(
            status=KycDocument.STATUS_REFUSE, rejection_reason=RESTORATION_REVOKED_REASON, reviewed_by=staff,
            reviewed_at=now, updated_at=now,
        )
    return len(stale)


def _revalidate_governance(staff, organization, now):
    """Revérification de la gouvernance (ADR 0010) : l'état d'administrateur principal est recalculé. S'il reste
    `MISSING`, son ancienneté repart de la restauration : sinon la commande planifiée réarchiverait l'organisation à la
    minute (l'ancienneté date d'avant l'archivage) ; la régularisation passe par la nomination (L1-02f)."""
    if refresh_primary_admin_state(organization, staff, STATE_CAUSE_RESTORATION):
        return
    if organization.primary_admin_state == Organization.PRIMARY_ADMIN_MISSING:
        Organization.objects.filter(pk=organization.pk).update(primary_admin_missing_since=now)
        organization.primary_admin_missing_since = now


# --- Retrait -------------------------------------------------------------------------------------------------------

def cancel_restoration_request(staff, request_id) -> Request:
    """Retire une demande ouverte (demande retirée par l'aide ; permission `prepare_organizationrestorationrequest`, même
    conflit d'intérêts). `OPEN` ou `READY_FOR_DECISION` -> `CANCELLED`, audit `ORG_RESTORATION_CANCELLED`, événement
    `cancelled`. Demande déjà close : `409 restoration_request_not_pending`."""
    _ensure_prepare(staff)
    known = _known_request(request_id)
    if _has_conflict(staff, known.organization_id, known.requester_id):
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'cancel')
    try:
        with transaction.atomic():
            organization = _lock_organization(known.organization_id)
            request = _lock_request(known.pk)
            if _has_conflict(staff, organization.pk, request.requester_id):
                raise _InterestConflict()
            now = timezone.now()
            if not _close_request(request, Request.STATUS_CANCELLED, now, decided_at=now):
                raise _not_pending_error()
            _audit(staff, AUDIT_CANCELLED, organization, request)
            _publish(organization, request, CHANGE_CANCELLED, staff)
    except _InterestConflict:
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'cancel')
    return _reload(known.pk)


# --- Commande planifiée (étape 4 de `process_organization_lifecycle`) ---------------------------------------------

def due_restoration_requests(now):
    """Demandes ouvertes échues (`restoration_request_ttl_days`) ou dont l'organisation n'est plus archivée."""
    cutoff = now - timedelta(days=get_identity_settings().restoration_request_ttl_days)
    return Request.objects.filter(status__in=Request.OPEN_STATUSES).filter(
        Q(created_at__lte=cutoff) | ~Q(organization__lifecycle_status=capabilities.LIFECYCLE_ARCHIVED),
    )


def void_restoration_request(request_id, now) -> bool:
    """Classe une demande échue ou sans objet en `VOID` (acteur nul), sous verrous, conditions relues. Idempotent.
    Renvoie vrai si cette requête l'a classée."""
    cutoff = now - timedelta(days=get_identity_settings().restoration_request_ttl_days)
    with transaction.atomic():
        known = Request.objects.filter(pk=request_id).values_list('organization_id', flat=True).first()
        if known is None:
            return False
        organization = _lock_organization(known)
        request = _lock_request(request_id)
        if request.status not in Request.OPEN_STATUSES:
            return False
        if organization.lifecycle_status != capabilities.LIFECYCLE_ARCHIVED:
            reason = Request.DECISION_ORGANIZATION_UNAVAILABLE
        elif request.created_at <= cutoff:
            reason = Request.DECISION_EXPIRED
        else:
            return False
        if not _close_request(request, Request.STATUS_VOID, now, decision_reason=reason, decided_at=now):
            return False
        _audit(None, AUDIT_VOIDED, organization, request, reason=reason)
        _publish(organization, request, CHANGE_VOIDED, None)
    return True

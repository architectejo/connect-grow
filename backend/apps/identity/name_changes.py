"""Changement de nom d'une organisation dont le nom est verrouillé (L1-20-B5 ; ADR 0011 D9, §4.7, §5.4, §6.7, §9 ; Q1, Q35).

Une organisation qui a un badge de vérification (pièce validée ou en cours d'examen) ou une demande de nom ouverte ne se
renomme pas par `PATCH` : un Administrateur principal ou un Administrateur dépose une DEMANDE (`create_name_change_request`,
mot de passe ressaisi), avec des pièces justificatives (types `NAME_CHANGE_PROOF`, `RCCM`, `ARRETE_ONG`, même validation que le
KYC, stockage privé). L'équipe « Vérification » décide dans le back-office (`review_name_change_request`).

Règles :
- Règle 3 (la vérification ne s'achète pas et ne se transmet pas) : une pièce rattachée à une demande qui n'est pas
  `COMPLETED` ne donne AUCUN badge (`KycDocument.counting_q`) ; un justificatif `NAME_CHANGE_PROOF` n'en donne jamais ; à
  l'application d'un changement de nom d'affichage ou de dénomination légale, les pièces ordinaires validées ou en attente
  (preuves de l'ANCIEN nom) sont refusées et doivent être redéposées : le nouveau nom n'hérite de rien. Une simple correction
  de faute de frappe garde les pièces.
- Double contrôle : la personne qui décide d'une approbation n'est jamais celle qui a validé une pièce rattachée à la demande
  (`403 four_eyes_required`), et aucune personne du personnel n'est membre, ancienne membre ou créatrice de l'organisation
  (`403 interest_conflict`, même règle que la décision KYB et la restauration). Refus journalisés (`ORG_NAME_CHANGE_DENIED`).
- Règle 10 et 12 : l'audit, l'outbox et les notifications ne contiennent que des UUID et des codes, JAMAIS un nom, ni ancien
  ni nouveau (les noms sont dans `OrganizationNameChangeRequest` et `OrganizationNameHistory`, d'accès restreint).
- Règle 11 : `display_name_change_requires_document` et `name_change_request_ttl_days` sont des réglages administrables.

Règles communes (ADR 0008 §5, ADR 0011 §6) : `transaction.atomic()` ; ressaisie du mot de passe AVANT le verrou ;
`_lock_organization` en premier, puis la demande, puis les pièces ; autorisation recalculée sous verrou ; audit synchrone ;
événement outbox dans la même transaction. Aucun service ne reçoit de plan ni de prix (règle 2).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module. Il n'importe ni
`lifecycle_ops` ni `restoration` (ceux-ci l'importent).
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ErrorDetail

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_PERMISSION, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.utils import parse_uuid
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from . import capabilities
from .governance import _staff_interest_conflict
from .models import KycDocument, Organization, OrganizationNameChangeRequest, OrganizationNameHistory
from .organizations import (
    NAME_MAX_LENGTH, NAME_MIN_LENGTH, OrganizationError, _authorize_member, _effective_owner_ids, _get_organization,
    _lock_organization, _require_reauthentication, get_identity_settings, has_verification_pieces, normalize_name,
    record_name_history,
)
from .restrictions import VERIFICATION_GROUP

Request = OrganizationNameChangeRequest

REQUEST_CAPABILITY = 'org.request_name_change'
REVIEW_PERMISSION = 'identity.review_organizationnamechangerequest'

REAUTH_REQUEST_NAME_CHANGE = 'request_name_change'

NOTE_MAX_LENGTH = 500
TYPES = tuple(value for value, _ in Request.TYPE_CHOICES)
REASONS = tuple(value for value, _ in Request.REASON_CHOICES)

DECISION_APPROVE = 'APPROVE'
DECISION_REJECT = 'REJECT'
DECISION_DOCUMENTS_REQUIRED = 'DOCUMENTS_REQUIRED'
DECISIONS = (DECISION_APPROVE, DECISION_REJECT, DECISION_DOCUMENTS_REQUIRED)
REJECT_REASONS = (
    Request.DECISION_DOCUMENTS_INSUFFICIENT, Request.DECISION_AUTHORITY_NOT_ESTABLISHED,
    Request.DECISION_NEW_ENTITY_REQUIRED, Request.DECISION_PROTECTED_NAME_CONFLICT, Request.DECISION_OTHER,
)

AUDIT_REQUESTED = 'ORG_NAME_CHANGE_REQUESTED'
AUDIT_CANCELLED = 'ORG_NAME_CHANGE_CANCELLED'
AUDIT_REVIEWED = 'ORG_NAME_CHANGE_REVIEWED'
AUDIT_VOIDED = 'ORG_NAME_CHANGE_VOIDED'
AUDIT_DENIED = 'ORG_NAME_CHANGE_DENIED'
AUDIT_CHANGED = 'ORG_NAME_CHANGED'
AUDIT_DOCUMENT_ATTACHED = 'ORG_NAME_CHANGE_DOCUMENT_ATTACHED'

EVENT_TYPE = 'identity.organization_name_change_changed'
CHANGE_REQUESTED = 'requested'
CHANGE_DOCUMENTS_REQUIRED = 'documents_required'
CHANGE_READY = 'ready'
CHANGE_COMPLETED = 'completed'
CHANGE_REJECTED = 'rejected'
CHANGE_CANCELLED = 'cancelled'
CHANGE_VOIDED = 'voided'

REVOKED_PIECE_REASON = "Le nom de l'organisation a changé : cette pièce doit être déposée de nouveau pour le nouveau nom."


# --- Erreurs ------------------------------------------------------------------------------------------------------

def _coded(message, code, http_status=status.HTTP_409_CONFLICT):
    return CodedAPIException(message, code, http_status)


def _not_found_error():
    return _coded("Cette demande de changement de nom n'existe pas.", 'name_change_request_not_found', status.HTTP_404_NOT_FOUND)


def _not_open_error():
    return _coded("Cette demande de changement de nom n'est plus en cours.", 'name_change_not_open')


def _field_error(field, message, code='invalid'):
    return serializers.ValidationError({field: [ErrorDetail(message, code=code)]})


def _four_eyes_error():
    return _coded(
        "La personne qui approuve ne peut pas être celle qui a validé une pièce de la demande.", 'four_eyes_required',
        status.HTTP_403_FORBIDDEN,
    )


def _interest_conflict_error():
    return OrganizationError(
        "Vous ne pouvez pas traiter une demande pour une organisation dont vous êtes ou avez été membre, ou que vous avez "
        "créée.", 'interest_conflict', status.HTTP_403_FORBIDDEN,
    )


class _InterestConflict(Exception):
    """Conflit d'intérêts découvert SOUS VERROU : rien n'est écrit, refus journalisé hors transaction."""


class _FourEyes(Exception):
    """Double contrôle violé, relu sous verrou."""


# --- Validation ---------------------------------------------------------------------------------------------------

def _clean_name(field, value):
    """Nom proposé : vide (inchangé) ou normalisé comme `Organization.name` (NFKC, homoglyphes, `invalid_name`)."""
    if value is None or value == '':
        return ''
    normalized = normalize_name(value)
    if normalized is None:
        raise _field_error(field, "Le nom contient un caractère non autorisé.", 'invalid_name')
    if not normalized:
        return ''
    if not NAME_MIN_LENGTH <= len(normalized) <= NAME_MAX_LENGTH:
        raise _field_error(
            field, f"Le nom doit contenir de {NAME_MIN_LENGTH} à {NAME_MAX_LENGTH} caractères.", 'invalid_name',
        )
    return normalized


def _clean_note(note):
    if note is None:
        return ''
    if not isinstance(note, str):
        raise _field_error('note', "Texte attendu.")
    note = note.strip()
    if len(note) > NOTE_MAX_LENGTH:
        raise _field_error('note', f"Au plus {NOTE_MAX_LENGTH} caractères.", 'max_length')
    return note


def _effective_changes(organization, change_type, display, legal):
    """Noms réellement modifiés (vide = inchangé). `nothing_to_change` (400) si rien ne change : la correction de faute de
    frappe et le changement de nom d'affichage portent sur le nom d'affichage, le changement de dénomination légale sur la
    dénomination légale (le nom d'affichage peut l'accompagner)."""
    new_display = display if display and display != organization.name else ''
    new_legal = legal if legal and legal != organization.legal_name else ''
    wanted = new_legal if change_type == Request.TYPE_LEGAL else new_display
    if not wanted:
        raise serializers.ValidationError({'proposed_display_name' if change_type != Request.TYPE_LEGAL else 'proposed_legal_name': [
            ErrorDetail("Indiquez un nom différent du nom actuel.", code='nothing_to_change'),
        ]})
    return new_display, new_legal


def documents_needed(request) -> bool:
    """Une pièce rattachée et VALIDÉE est exigée pour approuver (réglage `display_name_change_requires_document`)."""
    if request.change_type == Request.TYPE_LEGAL:
        return True
    if request.change_type == Request.TYPE_DISPLAY:
        return get_identity_settings().display_name_change_requires_document
    return False


# --- Événement, audit, lecture ------------------------------------------------------------------------------------

def _publish(organization, request, change, actor, **extra):
    """`identity.organization_name_change_changed` (ADR 0011 §7) : UUID et codes seulement, jamais un nom."""
    publish_event(
        'identity.organization_name_change_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'organization_id': str(organization.pk), 'request_id': str(request.pk), 'change_type': request.change_type,
            'change': change, 'requester_id': str(request.requested_by_id) if request.requested_by_id else None,
            'actor_id': str(actor.pk) if actor is not None else None, **extra,
        },
    )


def _audit(actor, action, organization, request, **extra):
    details = f"organization={organization.pk}; request={request.pk}; change_type={request.change_type}"
    for key, value in extra.items():
        details += f"; {key}={value}"
    record_audit(actor, action, target=request, details=details, context=(CONTEXT_ORGANIZATION, organization.pk))


def _lock_request(request_id) -> Request:
    return Request.objects.select_for_update().get(pk=request_id)


def _reload(request_id) -> Request:
    return Request.objects.select_related('organization').prefetch_related('documents').get(pk=request_id)


def _close(request, new_status, now, **fields) -> bool:
    """Clôture conditionnelle d'une demande ouverte (un seul gagnant). Renvoie vrai si cette requête l'a clôturée."""
    done = Request.objects.filter(pk=request.pk, status__in=Request.OPEN_STATUSES).update(
        status=new_status, updated_at=now, **fields,
    )
    if done:
        request.status = new_status
        for name, value in fields.items():
            setattr(request, name, value)
    return bool(done)


def held_request_ids(organization) -> set:
    """Demandes de l'organisation qui ne sont pas aboutes : leurs pièces ne sont pas des pièces ordinaires."""
    return set(Request.objects.filter(organization=organization).exclude(
        status=Request.STATUS_COMPLETED,
    ).values_list('pk', flat=True))


def get_open_request(organization):
    return Request.objects.filter(organization=organization, status__in=Request.OPEN_STATUSES).first()


# --- Création -----------------------------------------------------------------------------------------------------

def create_name_change_request(
    actor, organization_id, change_type, proposed_display_name, proposed_legal_name, reason_code, note, confirm, password,
) -> Request:
    """Demande de changement de nom (`org.request_name_change` : Administrateur principal et Administrateur ; permise sous
    `PROFILE_EDIT_BLOCK`, refusée sous suspension totale, fermeture et archivage). Ordre : validation du corps (400 :
    `change_type`, `reason_code`, noms `invalid_name`, `nothing_to_change`, `confirm`), autorisation, RESSAISIE du mot de
    passe (403 `reauthentication_failed`, limiteur `org_reauth`), puis, sous verrou, autorisation refaite et :
    `409 name_change_already_open` (une seule demande ouverte), `409 name_change_not_required` (le nom n'est pas verrouillé :
    modifier par `PATCH`). Instantané des noms actuels ; statut initial : `PENDING_REVIEW` pour une correction de faute de
    frappe, `DOCUMENTS_REQUIRED` pour une dénomination légale, et pour un nom d'affichage selon
    `display_name_change_requires_document`. Audit `ORG_NAME_CHANGE_REQUESTED`, événement `requested`."""
    if change_type not in TYPES:
        raise _field_error('change_type', "Choisissez un type de modification valide.", 'invalid_choice')
    if reason_code not in REASONS:
        raise _field_error('reason_code', "Choisissez un motif valide.", 'invalid_choice')
    display = _clean_name('proposed_display_name', proposed_display_name)
    legal = _clean_name('proposed_legal_name', proposed_legal_name)
    if legal and change_type != Request.TYPE_LEGAL:
        raise _field_error(
            'proposed_legal_name', "La dénomination légale se change par une demande de ce type.", 'not_applicable',
        )
    note = _clean_note(note)
    if confirm is not True:
        raise _field_error('confirm', "Confirmez la demande de changement de nom.", 'confirmation_required')
    organization = _get_organization(organization_id)
    _authorize_member(actor, organization, REQUEST_CAPABILITY)
    _require_reauthentication(actor, organization, confirm, password, REAUTH_REQUEST_NAME_CHANGE)
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(actor, organization, REQUEST_CAPABILITY)
        new_display, new_legal = _effective_changes(organization, change_type, display, legal)
        if get_open_request(organization) is not None:
            raise _coded(
                "Une demande de changement de nom est déjà ouverte pour cette organisation.", 'name_change_already_open',
            )
        if not has_verification_pieces(organization):
            raise _coded(
                "Le nom n'est pas verrouillé : modifiez-le directement dans le profil de l'organisation.",
                'name_change_not_required',
            )
        initial = Request.STATUS_PENDING_REVIEW
        if change_type == Request.TYPE_LEGAL or (
            change_type == Request.TYPE_DISPLAY and get_identity_settings().display_name_change_requires_document
        ):
            initial = Request.STATUS_DOCUMENTS_REQUIRED
        request = Request.objects.create(
            organization=organization, requested_by=actor, change_type=change_type,
            current_display_name=organization.name, current_legal_name=organization.legal_name,
            proposed_display_name=new_display, proposed_legal_name=new_legal, reason_code=reason_code,
            requester_note=note, status=initial,
        )
        _audit(actor, AUDIT_REQUESTED, organization, request, reason=reason_code, status=initial, reauth='true')
        _publish(organization, request, CHANGE_REQUESTED, actor)
    return _reload(request.pk)


# --- Pièces justificatives ----------------------------------------------------------------------------------------

def lock_open_request(organization, request_id) -> Request:
    """Demande OUVERTE de CETTE organisation, verrouillée (appelé sous verrou d'organisation par le dépôt de pièces).
    Inexistante ou d'une autre organisation : `404 name_change_request_not_found` ; close : `409 name_change_not_open`."""
    parsed = parse_uuid(request_id)
    known = Request.objects.filter(pk=parsed, organization=organization).exists() if parsed is not None else False
    if not known:
        raise _not_found_error()
    request = _lock_request(parsed)
    if request.status not in Request.OPEN_STATUSES:
        raise _not_open_error()
    return request


def document_attached(actor, organization, request):
    """Après le dépôt d'une pièce rattachée (dans la transaction du dépôt) : une demande en attente de pièces passe à
    l'examen (`DOCUMENTS_REQUIRED -> PENDING_REVIEW`). Audit et événement `ready` à ce passage."""
    now = timezone.now()
    moved = Request.objects.filter(pk=request.pk, status=Request.STATUS_DOCUMENTS_REQUIRED).update(
        status=Request.STATUS_PENDING_REVIEW, updated_at=now,
    )
    if moved:
        request.status = Request.STATUS_PENDING_REVIEW
        _audit(actor, AUDIT_DOCUMENT_ATTACHED, organization, request, status=request.status)
        _publish(organization, request, CHANGE_READY, actor)


# --- Lecture et annulation ----------------------------------------------------------------------------------------

def list_name_change_requests(actor, organization_id):
    """Demandes de l'organisation, plus récentes d'abord (`org.request_name_change`). Lecture permise aussi sur une
    organisation suspendue, en fermeture ou archivée (l'historique reste lisible)."""
    organization = _get_organization(organization_id)
    _authorize_member(actor, organization, REQUEST_CAPABILITY, state_exempt_read=True)
    return Request.objects.filter(organization=organization).prefetch_related('documents').order_by('-created_at', '-pk')


def cancel_name_change_request(actor, organization_id, request_id) -> Request:
    """Annule une demande ouverte : le demandeur ou l'Administrateur principal effectif (`403 DENY_PERMISSION` pour tout
    autre membre qui a la capacité). Demande inexistante ou d'une autre organisation : `404` ; déjà close : `409
    name_change_not_open`. Audit `ORG_NAME_CHANGE_CANCELLED`, événement `cancelled`."""
    organization = _get_organization(organization_id)
    _authorize_member(actor, organization, REQUEST_CAPABILITY)
    parsed = parse_uuid(request_id)
    if parsed is None or not Request.objects.filter(pk=parsed, organization=organization).exists():
        raise _not_found_error()
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(actor, organization, REQUEST_CAPABILITY)
        request = _lock_request(parsed)
        if request.requested_by_id != actor.pk and actor.pk not in _effective_owner_ids(organization.pk):
            raise ContextDenied(DENY_PERMISSION, "Seuls le demandeur et l'administrateur principal peuvent annuler.")
        now = timezone.now()
        if not _close(request, Request.STATUS_CANCELLED, now, decided_at=now):
            raise _not_open_error()
        _audit(actor, AUDIT_CANCELLED, organization, request)
        _publish(organization, request, CHANGE_CANCELLED, actor)
    return _reload(parsed)


# --- Effets de bord : classement sans suite -----------------------------------------------------------------------

def _void(organization, request, reason, now, actor=None) -> bool:
    if _close(request, Request.STATUS_VOID, now, void_reason=reason, decided_at=now):
        _audit(actor, AUDIT_VOIDED, organization, request, reason=reason)
        _publish(organization, request, CHANGE_VOIDED, actor)
        return True
    return False


def void_open_requests(actor, organization, reason=Request.VOID_ORGANIZATION_UNAVAILABLE) -> int:
    """Classe sans suite la demande ouverte de l'organisation (elle entre en fermeture ou est archivée, ADR 0011 §5.1).
    Dans la transaction de l'appelant, organisation verrouillée."""
    now = timezone.now()
    voided = 0
    for request in Request.objects.filter(organization=organization, status__in=Request.OPEN_STATUSES):
        voided += _void(organization, request, reason, now, actor)
    return voided


def _expiry_cutoff(now):
    return now - timedelta(days=get_identity_settings().name_change_request_ttl_days)


def due_name_change_requests(now):
    """Demandes ouvertes échues (`name_change_request_ttl_days`) ou dont l'organisation n'est plus exploitable."""
    return Request.objects.filter(status__in=Request.OPEN_STATUSES).filter(
        Q(created_at__lte=_expiry_cutoff(now)) | ~Q(organization__lifecycle_status__in=(
            capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT,
        )),
    )


def void_name_change_request(request_id, now) -> bool:
    """Classe une demande échue ou sans objet en `VOID` (acteur nul), sous verrous, conditions relues. Idempotent."""
    cutoff = _expiry_cutoff(now)
    with transaction.atomic():
        organization_id = Request.objects.filter(pk=request_id).values_list('organization_id', flat=True).first()
        if organization_id is None:
            return False
        organization = _lock_organization(organization_id)
        request = _lock_request(request_id)
        if request.status not in Request.OPEN_STATUSES:
            return False
        if organization.lifecycle_status not in (capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT):
            reason = Request.VOID_ORGANIZATION_UNAVAILABLE
        elif request.created_at <= cutoff:
            reason = Request.VOID_EXPIRED
        else:
            return False
        return _void(organization, request, reason, now)


# --- Revue par l'équipe « Vérification » --------------------------------------------------------------------------

def _ensure_reviewer(staff):
    """Compte du personnel actif détenteur de la permission ; un superutilisateur doit appartenir explicitement au groupe
    « Vérification » (séparation des fonctions, ADR 0010 revue S4)."""
    message = "Vous n'avez pas le droit de décider d'une demande de changement de nom."
    if staff is None or not staff.is_authenticated or not staff.is_active or not staff.has_perm(REVIEW_PERMISSION):
        raise ContextDenied(DENY_PERMISSION, message)
    if staff.is_superuser and not staff.groups.filter(name=VERIFICATION_GROUP).exists():
        raise ContextDenied(DENY_PERMISSION, message)


def _has_conflict(staff, organization_id, requester_id) -> bool:
    return _staff_interest_conflict(staff, organization_id, requester_id)


def _violates_four_eyes(staff, request) -> bool:
    """La personne qui approuve a validé (ou refusé) une pièce rattachée à la demande : elle ne décide pas seule."""
    return KycDocument.objects.filter(name_change_request=request, reviewed_by=staff).exists()


def _deny(staff, organization_id, request, reason, operation):
    """Refus journalisé HORS transaction ; renvoie l'erreur à lever."""
    record_audit(
        staff, AUDIT_DENIED, target=request if request is not None else Organization(pk=organization_id),
        details=f"organization={organization_id}; reason={reason}; operation={operation}",
        context=(CONTEXT_ORGANIZATION, organization_id),
    )
    return _four_eyes_error() if reason == 'four_eyes_required' else _interest_conflict_error()


def review_name_change_request(staff, request_id, decision, decision_reason=None) -> Request:
    """Décision du personnel (permission `review_organizationnamechangerequest`, groupe « Vérification »).

    - `APPROVE` : demande `PENDING_REVIEW`, non échue ; organisation exploitable ; nom courant égal à l'instantané (sinon
      `VOID name_changed_meanwhile` et 409) ; pièce rattachée VALIDÉE si elle est exigée (`409 name_change_documents_missing`) ;
      DOUBLE CONTRÔLE (`403 four_eyes_required`). Applique le nom, écrit `OrganizationNameHistory`, rétablit l'état de
      vérification (voir l'en-tête du module), audit `ORG_NAME_CHANGED`, événements `identity.organization_updated` et
      `name_change_changed` (`completed`).
    - `REJECT` (`decision_reason` de `REJECT_REASONS`) : demande ouverte -> `REJECTED`.
    - `DOCUMENTS_REQUIRED` : `PENDING_REVIEW -> DOCUMENTS_REQUIRED` (motif `documents_insufficient`).
    Conflit d'intérêts : `403 interest_conflict`. Refus journalisés hors transaction, même quand ils ne se révèlent que sous
    verrou. Demande close : `409 name_change_not_open`."""
    _ensure_reviewer(staff)
    if decision not in DECISIONS:
        raise _field_error('decision', "Décision inconnue : « APPROVE », « REJECT » ou « DOCUMENTS_REQUIRED ».", 'invalid_choice')
    if decision == DECISION_REJECT:
        if decision_reason not in REJECT_REASONS:
            raise _field_error('decision_reason', "Motif inconnu.", 'invalid_choice')
    elif decision == DECISION_APPROVE:
        if decision_reason not in (None, '', Request.DECISION_APPROVED):
            raise _field_error('decision_reason', "Motif inconnu.", 'invalid_choice')
        decision_reason = Request.DECISION_APPROVED
    else:
        decision_reason = Request.DECISION_DOCUMENTS_INSUFFICIENT
    parsed = parse_uuid(request_id)
    known = Request.objects.filter(pk=parsed).first() if parsed is not None else None
    if known is None:
        raise _not_found_error()
    if _has_conflict(staff, known.organization_id, known.requested_by_id):
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'review')
    if decision == DECISION_APPROVE and _violates_four_eyes(staff, known):
        raise _deny(staff, known.organization_id, known, 'four_eyes_required', 'review')
    unavailable = None
    try:
        with transaction.atomic():
            organization = _lock_organization(known.organization_id)
            request = _lock_request(known.pk)
            if _has_conflict(staff, organization.pk, request.requested_by_id):
                raise _InterestConflict()
            if decision == DECISION_APPROVE and _violates_four_eyes(staff, request):
                raise _FourEyes()
            now = timezone.now()
            if request.status not in Request.OPEN_STATUSES or request.created_at <= _expiry_cutoff(now):
                raise _not_open_error()
            if organization.lifecycle_status not in (capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT):
                _void(organization, request, Request.VOID_ORGANIZATION_UNAVAILABLE, now)
                unavailable = _not_open_error()
            elif decision == DECISION_APPROVE and (
                organization.name != request.current_display_name or organization.legal_name != request.current_legal_name
            ):
                _void(organization, request, Request.VOID_NAME_CHANGED_MEANWHILE, now)
                unavailable = _coded(
                    "Le nom de l'organisation a changé entre-temps : la demande est classée sans suite.",
                    'name_changed_meanwhile',
                )
            elif decision == DECISION_REJECT:
                _reject(staff, organization, request, decision_reason, now)
            elif decision == DECISION_DOCUMENTS_REQUIRED:
                _ask_documents(staff, organization, request, now)
            else:
                _approve(staff, organization, request, now)
    except _FourEyes:
        raise _deny(staff, known.organization_id, known, 'four_eyes_required', 'review')
    except _InterestConflict:
        raise _deny(staff, known.organization_id, known, 'interest_conflict', 'review')
    if unavailable is not None:
        raise unavailable
    return _reload(known.pk)


def _reject(staff, organization, request, decision_reason, now):
    if not _close(request, Request.STATUS_REJECTED, now, reviewed_by=staff, decided_at=now, decision_reason=decision_reason):
        raise _not_open_error()
    _audit(staff, AUDIT_REVIEWED, organization, request, decision='REJECT', decision_reason=decision_reason)
    _publish(organization, request, CHANGE_REJECTED, staff)


def _ask_documents(staff, organization, request, now):
    """`PENDING_REVIEW -> DOCUMENTS_REQUIRED` : la demande reste ouverte, le demandeur dépose de nouvelles pièces."""
    moved = Request.objects.filter(pk=request.pk, status=Request.STATUS_PENDING_REVIEW).update(
        status=Request.STATUS_DOCUMENTS_REQUIRED, reviewed_by=staff, updated_at=now,
        decision_reason=Request.DECISION_DOCUMENTS_INSUFFICIENT,
    )
    if not moved:
        raise _coded("Cette demande n'est pas en cours d'examen.", 'name_change_not_ready')
    request.status = Request.STATUS_DOCUMENTS_REQUIRED
    _audit(
        staff, AUDIT_REVIEWED, organization, request, decision='DOCUMENTS_REQUIRED',
        decision_reason=Request.DECISION_DOCUMENTS_INSUFFICIENT,
    )
    _publish(organization, request, CHANGE_DOCUMENTS_REQUIRED, staff)


def _reset_verifications(staff, organization, request, now) -> int:
    """Le nouveau nom n'hérite pas du statut vérifié : les pièces ordinaires validées ou en attente (preuves de l'ancien
    nom) sont REFUSÉES (à redéposer) ; celles de la demande, aboutie à cet instant, deviennent des pièces ordinaires."""
    stale = list(KycDocument.objects.select_for_update().filter(
        KycDocument.counting_q(), organization=organization,
        status__in=(KycDocument.STATUS_VALIDE, KycDocument.STATUS_EN_ATTENTE),
    ).exclude(name_change_request=request))
    for document in stale:
        record_audit(
            staff, 'KYC_REVOKED', target=document,
            details=(
                f"organization={organization.pk}; document_type={document.document_type}; "
                f"previous_status={document.status}; reason=name_changed; request={request.pk}"
            ),
            context=(CONTEXT_ORGANIZATION, organization.pk),
        )
        KycDocument.objects.filter(pk=document.pk).update(
            status=KycDocument.STATUS_REFUSE, rejection_reason=REVOKED_PIECE_REASON, reviewed_by=staff, reviewed_at=now,
            updated_at=now,
        )
    return len(stale)


def _approve(staff, organization, request, now):
    """Application du nouveau nom sous verrous (organisation, demande, pièces)."""
    if request.status != Request.STATUS_PENDING_REVIEW:
        raise _coded("Cette demande n'est pas prête pour une décision : des pièces sont attendues.", 'name_change_not_ready')
    if capabilities.MEASURE_FULL_SUSPENSION in capabilities.parse_measures(organization.active_restriction_measures):
        raise _coded(
            "Cette organisation est suspendue : la demande ne peut pas être décidée.", 'organization_not_operational',
        )
    if documents_needed(request) and not KycDocument.objects.select_for_update().filter(
        name_change_request=request, status=KycDocument.STATUS_VALIDE,
    ).exists():
        raise _coded(
            "Au moins une pièce justificative validée est nécessaire pour approuver cette demande.",
            'name_change_documents_missing',
        )
    old_display, old_legal = organization.name, organization.legal_name
    new_display = request.proposed_display_name or old_display
    new_legal = request.proposed_legal_name or old_legal
    if not _close(
        request, Request.STATUS_COMPLETED, now, reviewed_by=staff, decided_at=now, applied_at=now,
        decision_reason=Request.DECISION_APPROVED,
    ):
        raise _not_open_error()
    Organization.objects.filter(pk=organization.pk).update(name=new_display, legal_name=new_legal, updated_at=now)
    organization.name, organization.legal_name = new_display, new_legal
    record_name_history(
        organization, request.change_type, old_display, new_display, old_legal, new_legal, staff, request=request,
    )
    reset = 0
    if request.change_type != Request.TYPE_TYPO:
        reset = _reset_verifications(staff, organization, request, now)
    fields = [name for name, old, new in (('name', old_display, new_display), ('legal_name', old_legal, new_legal)) if old != new]
    _audit(staff, AUDIT_REVIEWED, organization, request, decision='APPROVE', decision_reason=Request.DECISION_APPROVED)
    _audit(staff, AUDIT_CHANGED, organization, request, verifications_reset=reset)
    publish_event(
        'identity.organization_updated', aggregate_type='organization', aggregate_id=organization.pk,
        payload={'organization_id': str(organization.pk), 'fields': fields, 'actor_id': str(staff.pk)},
    )
    _publish(organization, request, CHANGE_COMPLETED, staff, verifications_reset=bool(reset))

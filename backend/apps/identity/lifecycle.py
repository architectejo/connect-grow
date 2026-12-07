"""Cycle de vie des organisations : état, transitions, historique (L1-17-B1 ; ADR 0011 D2, §4.5, §5.1).

Axe INDÉPENDANT des restrictions, de la gouvernance et de la revue de création (règle 8) : aucune transition du cycle de
vie ne pose ni ne lève une restriction. Ce module ne contient que le noyau partagé (transition validée, historique,
lecture présentable) ; les opérations de fermeture, de dormance, d'archivage par le personnel et de restauration s'y
ajouteront (L1-17-B3, B4). Il n'importe pas `organizations.py` (c'est lui qui l'importe).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
from django.utils import timezone
from rest_framework import status

from apps.common.contexts import DENY_OBJECT_STATE, DENY_RELATION, DENY_RESTRICTION, DENY_SECURITY, ContextDenied
from apps.common.exception_handler import CodedAPIException

from . import capabilities
from .capabilities import (
    LIFECYCLE_ACTIVE, LIFECYCLE_ARCHIVED, LIFECYCLE_CLOSING, LIFECYCLE_DORMANT, LIFECYCLE_ERASED,
)
from .models import Organization, OrganizationLifecycleTransition

# Codes de la dernière transition (`Organization.lifecycle_reason`, ADR 0011 §4.1).
REASON_MEMBER_CLOSURE = 'member_closure'
REASON_CLOSURE_CANCELLED = 'closure_cancelled'
REASON_DORMANCY = 'dormancy'
REASON_RESUMED = 'resumed'
REASON_ACTIVITY_DETECTED = 'activity_detected'
REASON_ORPHANED = 'orphaned'
REASON_STAFF_DECISION = 'staff_decision'
REASON_RESTORED = 'restored'
REASON_LEGACY_STATUS = 'legacy_status'

# Origine présentée aux administrateurs (contrat L1-17 §0.1, C6) : qui a provoqué la dernière transition, jamais
# l'auteur ni le motif détaillé.
ORIGIN_MEMBERS = 'MEMBERS'
ORIGIN_CONNECTE_PLUS = 'CONNECTE_PLUS'
ORIGIN_AUTOMATIC = 'AUTOMATIC'
_REASON_ORIGIN = {
    REASON_MEMBER_CLOSURE: ORIGIN_MEMBERS,
    REASON_CLOSURE_CANCELLED: ORIGIN_MEMBERS,
    REASON_RESUMED: ORIGIN_MEMBERS,
    REASON_STAFF_DECISION: ORIGIN_CONNECTE_PLUS,
    REASON_RESTORED: ORIGIN_CONNECTE_PLUS,
    REASON_LEGACY_STATUS: ORIGIN_CONNECTE_PLUS,
    REASON_DORMANCY: ORIGIN_AUTOMATIC,
    REASON_ACTIVITY_DETECTED: ORIGIN_AUTOMATIC,
    REASON_ORPHANED: ORIGIN_AUTOMATIC,
}

# Machine d'états (§5.1) : toute autre transition est refusée (`409 invalid_lifecycle_transition`).
ALLOWED_TRANSITIONS = {
    LIFECYCLE_ACTIVE: frozenset({LIFECYCLE_DORMANT, LIFECYCLE_CLOSING, LIFECYCLE_ARCHIVED}),
    LIFECYCLE_DORMANT: frozenset({LIFECYCLE_ACTIVE, LIFECYCLE_CLOSING, LIFECYCLE_ARCHIVED}),
    LIFECYCLE_CLOSING: frozenset({LIFECYCLE_ACTIVE, LIFECYCLE_ARCHIVED}),
    LIFECYCLE_ARCHIVED: frozenset({LIFECYCLE_ACTIVE, LIFECYCLE_ERASED}),
    LIFECYCLE_ERASED: frozenset(),
}


MSG_SUSPENDED = "Cette organisation est suspendue."
MSG_ARCHIVED = "Cette organisation est archivée."
MSG_CLOSING = "La fermeture de cette organisation est en cours."
MSG_NOT_MEMBER = "Vous n'êtes pas membre de cette organisation."
MSG_RESTRICTED = "Cette action est actuellement restreinte pour cette organisation."


def gate_denial(capability, lifecycle_status, measures):
    """`ContextDenied` (messages uniformes, jamais de nom ni de motif) si `capabilities.organization_gate` refuse cette
    capacité à un MEMBRE de l'organisation dans cet état, sinon `None`. Point unique d'application de la garde pour
    `acting` (`X-Context`, `authorize_on`) et `organizations._authorize_member`."""
    code = capabilities.organization_gate(capability, lifecycle_status, measures)
    if code is None:
        return None
    if code == DENY_SECURITY:
        return ContextDenied(DENY_SECURITY, MSG_SUSPENDED)
    if code == DENY_OBJECT_STATE:
        return ContextDenied(DENY_OBJECT_STATE, MSG_CLOSING if lifecycle_status == LIFECYCLE_CLOSING else MSG_ARCHIVED)
    if code == DENY_RELATION:
        return ContextDenied(DENY_RELATION, MSG_NOT_MEMBER)
    raise AssertionError(f"Code de garde inattendu : {code}")


def restriction_denial(capability, measures):
    """Contrôle 6 de l'ordre (ADR 0011 §4.2) : `ContextDenied(DENY_RESTRICTION, measure=…)` si une restriction CIBLÉE en
    vigueur retire cette capacité à un MEMBRE qui la détient, sinon `None`. À appeler APRÈS l'état, le compte, le rôle et le
    périmètre (un membre sans la capacité reçoit `DENY_PERMISSION` et n'apprend rien de la restriction). Le message est
    uniforme : ni catégorie, ni motif, ni date."""
    measure = capabilities.blocking_measure(capability, measures)
    if measure is None:
        return None
    return ContextDenied(DENY_RESTRICTION, MSG_RESTRICTED, measure=measure)


def lifecycle_origin(reason):
    """Origine (`MEMBERS`, `CONNECTE_PLUS`, `AUTOMATIC`) d'un code de transition, `None` s'il n'y en a pas."""
    return _REASON_ORIGIN.get(reason)


def invalid_transition_error():
    return CodedAPIException(
        "Ce changement d'état de l'organisation n'est pas possible.", 'invalid_lifecycle_transition',
        status.HTTP_409_CONFLICT,
    )


def change_lifecycle(organization, to_status, reason, actor=None, request_id=None, closure_effective_at=None):
    """Transition du cycle de vie, DANS la transaction de l'appelant et ORGANISATION VERROUILLÉE : mise à jour
    conditionnelle depuis l'état lu (un seul gagnant), `lifecycle_changed_at`, `lifecycle_reason`, ligne
    d'historique append-only. L'audit et les événements sont à la charge de l'appelant (actions et charges utiles
    propres à chaque opération). `actor` nul = système. Transition hors de la machine d'états : 409."""
    from_status = organization.lifecycle_status
    if to_status not in ALLOWED_TRANSITIONS.get(from_status, frozenset()):
        raise invalid_transition_error()
    now = timezone.now()
    done = Organization.objects.filter(pk=organization.pk, lifecycle_status=from_status).update(
        lifecycle_status=to_status, lifecycle_changed_at=now, lifecycle_reason=reason,
        closure_effective_at=closure_effective_at if to_status == LIFECYCLE_CLOSING else None,
    )
    if not done:
        raise invalid_transition_error()
    organization.lifecycle_status, organization.lifecycle_changed_at = to_status, now
    organization.lifecycle_reason = reason
    organization.closure_effective_at = closure_effective_at if to_status == LIFECYCLE_CLOSING else None
    OrganizationLifecycleTransition.objects.create(
        organization=organization, from_status=from_status, to_status=to_status, reason=reason, actor=actor,
        request_id=request_id,
    )


def lifecycle_block(organization, include_origin):
    """Objet `Lifecycle` du contrat (§0.2). `origin` n'est servi qu'aux détenteurs de `org.view_restrictions`."""
    status_value = organization.lifecycle_status
    return {
        'status': status_value,
        'since': organization.lifecycle_changed_at,
        'closure_effective_at': organization.closure_effective_at if status_value == LIFECYCLE_CLOSING else None,
        'origin': lifecycle_origin(organization.lifecycle_reason) if include_origin else None,
    }


def role_sees_origin(role) -> bool:
    """`origin` (C6) : seulement les rôles qui ont `org.view_restrictions`."""
    return role is not None and capabilities.role_has_capability(role, 'org.view_restrictions')


def is_operational(organization) -> bool:
    """Cycle de vie « opérationnel » (`ACTIVE` ou `DORMANT`), indépendamment des restrictions."""
    return organization is not None and organization.lifecycle_status in capabilities.OPERATIONAL_LIFECYCLES


def legacy_status(organization) -> str:
    """Champ d'API `status` DÉRIVÉ et DÉPRÉCIÉ (contrat L1-17 §1.1) : `SUSPENDED` si suspension totale, sinon
    `ARCHIVED` pour `CLOSING`/`ARCHIVED` (`ERASED` n'est jamais servi), sinon `ACTIVE`. Retiré par L1-19-B2."""
    measures = capabilities.parse_measures(organization.active_restriction_measures)
    if capabilities.MEASURE_FULL_SUSPENSION in measures:
        return 'SUSPENDED'
    if organization.lifecycle_status in (LIFECYCLE_CLOSING, LIFECYCLE_ARCHIVED, LIFECYCLE_ERASED):
        return 'ARCHIVED'
    return 'ACTIVE'

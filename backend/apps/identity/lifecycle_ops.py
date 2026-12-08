"""Opérations du cycle de vie des organisations (L1-17-B3 ; ADR 0011 D7, D8, D6 a, §5.1, §6.3 à §6.5, §8) : fermeture
demandée par les membres (avec délai, registre d'obligations, annulation), confirmation d'activité d'une organisation
dormante, archivage par le personnel, et commande planifiée (finalisation des fermetures, dormance, orpheline).

Le noyau partagé (transition validée, historique, lecture présentable) reste dans `lifecycle.py`, que `organizations.py`
importe ; ce module importe `organizations.py` et `restrictions.py` (verrou, autorisation, ressaisie, restrictions
système) et n'est donc jamais importé par eux.

Règles communes (ADR 0008 §5, ADR 0010 §6) : `transaction.atomic()` ; ressaisie du mot de passe AVANT le verrou ;
`_lock_organization` en premier ; autorisation recalculée sous verrou ; audit synchrone ; événements outbox dans la même
transaction. Les `details` d'audit et les charges utiles ne contiennent que des UUID et des codes : JAMAIS un nom, un
motif libre ni une donnée personnelle (règle 10). Aucun service ne reçoit de plan, de prix ni de droit commercial
(règle 2). Aucune transition ne pose ni ne lève de restriction (D2), sauf les restrictions SYSTÈME de gouvernance (D6 a).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from importlib import import_module

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import serializers

from apps.common.contexts import CONTEXT_ORGANIZATION, ContextDenied
from apps.common.utils import parse_uuid
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from . import capabilities, governance, lifecycle, name_changes
from .models import Membership, Organization, OrganizationLifecycleTransition, OrganizationRestriction
from .organizations import (
    STATUS_REASON_ARCHIVED, STATUS_REASON_CLOSING, STATUS_REASON_DORMANT, STATUS_REASON_RESUMED, OrganizationError,
    _authorize_member, _get_organization, _lock_organization, _publish_status_change, _require_reauthentication,
    get_identity_settings,
)
from .restrictions import (
    _ensure_permission, _refuse_on_interest_conflict, impose_system_restriction, lift_system_restrictions,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 500

# Motifs codés (contrat L1-17 §3.1 pour les membres, ADR 0011 §6.3 pour le personnel).
CLOSURE_REASONS = ('activity_ended', 'duplicate', 'merged_into_other', 'no_longer_needed', 'other')
STAFF_ARCHIVE_REASONS = ('duplicate', 'fraud_confirmed', 'legal_decision', 'orphaned_unresolved', 'other')
ARCHIVE_STAFF_PERMISSION = 'identity.archive_organization_staff'

REAUTH_CLOSE_ORGANIZATION = 'close_organization'

AUDIT_CLOSURE_REQUESTED = 'ORG_CLOSURE_REQUESTED'
AUDIT_CLOSURE_CANCELLED = 'ORG_CLOSURE_CANCELLED'
AUDIT_ARCHIVED = 'ORG_ARCHIVED'
AUDIT_DORMANT = 'ORG_DORMANT'
AUDIT_RESUMED = 'ORG_RESUMED'

# Registre d'obligations ouvertes (§6.4).
OBLIGATION_PROVIDER_UNAVAILABLE = 'provider_unavailable'
_OBLIGATION_CODE = re.compile(r'^[a-z][a-z0-9_]{0,39}$')
GOVERNANCE_CATEGORY = 'governance'
LIFT_REASON_GOVERNANCE_RESTORED = 'governance_restored'


# --- Registre d'obligations (§6.4) --------------------------------------------------------------------------------

def open_closure_obligations(organization) -> list:
    """Codes des obligations ouvertes d'une organisation, lus par les `services.py` des autres modules inscrits dans le
    réglage `IDENTITY_CLOSURE_OBLIGATION_PROVIDERS` (liste de chemins de modules, même patron que
    `moderation.TARGET_RESOLVERS`). Chaque module expose `open_closure_obligations(context_type, context_id) -> list[str]`
    (codes comme `payments_open`, `refunds_open`, `tickets_sold`, `subscriptions_active` ; jamais de donnée personnelle).
    V1 : liste vide. ÉCHEC FERMÉ : un module absent, en erreur ou qui renvoie un code invalide compte comme obligation
    ouverte `provider_unavailable` (la fermeture attend, elle ne perd pas d'obligation). Lecture seule, sans transaction
    commune avec les autres domaines (le cron revérifie). Renvoie une liste triée sans doublon."""
    codes = set()
    for path in getattr(settings, 'IDENTITY_CLOSURE_OBLIGATION_PROVIDERS', ()):
        try:
            module = import_module(path)
            # Savepoint : une lecture qui échoue ne casse pas la transaction de fermeture.
            with transaction.atomic():
                result = list(module.open_closure_obligations(CONTEXT_ORGANIZATION, organization.pk))
            for code in result:
                codes.add(code if isinstance(code, str) and _OBLIGATION_CODE.match(code) else OBLIGATION_PROVIDER_UNAVAILABLE)
        except Exception:  # noqa: BLE001 : échec fermé, quel que soit le fournisseur
            logger.warning("Fournisseur d'obligations de fermeture indisponible : %s", path)
            codes.add(OBLIGATION_PROVIDER_UNAVAILABLE)
    return sorted(codes)


# --- Noyau d'une transition ---------------------------------------------------------------------------------------

def _iso(value):
    return value.isoformat() if value else None


def _publish_lifecycle(organization, from_status, to_status, reason, actor, extra=None):
    """`identity.organization_lifecycle_changed` (ADR 0011 §7) : UUID et codes seulement (jamais nom, motif libre)."""
    publish_event(
        'identity.organization_lifecycle_changed', aggregate_type='organization', aggregate_id=organization.pk,
        payload={
            'organization_id': str(organization.pk), 'from_status': from_status, 'to_status': to_status,
            'reason': reason, 'actor_id': str(actor.pk) if actor is not None else None, 'request_id': None,
            'closure_effective_at': _iso(organization.closure_effective_at), **(extra or {}),
        },
    )


def _transition(
    organization, to_status, reason, actor, audit_action, audit_details, status_reason, touch_activity=False,
    effective_at=None, extra_payload=None, status_extra=None, request_id=None,
):
    """Transition COMPLÈTE dans la transaction de l'appelant, organisation verrouillée : écriture et historique
    (`lifecycle.change_lifecycle`), audit, nominations ouvertes invalidées à l'entrée en `CLOSING` ou `ARCHIVED` (§5.1),
    événements de cycle de vie et de visibilité (`deliver_now`, ADR 0006 §19.3 n°3)."""
    from_status = organization.lifecycle_status
    lifecycle.change_lifecycle(
        organization, to_status, reason, actor, request_id=request_id, closure_effective_at=effective_at,
    )
    if touch_activity:
        now = timezone.now()
        Organization.objects.filter(pk=organization.pk).update(last_activity_at=now)
        organization.last_activity_at = now
    record_audit(
        actor, audit_action, target=organization, details=f"organization={organization.pk}; {audit_details}",
        context=(CONTEXT_ORGANIZATION, organization.pk),
    )
    if to_status in (capabilities.LIFECYCLE_CLOSING, capabilities.LIFECYCLE_ARCHIVED):
        governance.void_open_nominations(actor, organization)
        name_changes.void_open_requests(actor, organization)
    _publish_lifecycle(organization, from_status, to_status, reason, actor, extra_payload)
    _publish_status_change(organization, status_reason, actor, status_extra)


def _archive(organization, reason, actor, ground=None):
    """`-> ARCHIVED` (fermeture finalisée, orpheline ou décision du personnel). Audit `ORG_ARCHIVED`."""
    details = f"reason={reason}"
    details += f"; ground={ground}; obligations=not_checked" if ground else "; obligations=none"
    _transition(
        organization, capabilities.LIFECYCLE_ARCHIVED, reason, actor, AUDIT_ARCHIVED, details, STATUS_REASON_ARCHIVED,
        status_extra={'lifecycle_reason': reason},
    )


# --- Fermeture par les membres (D7) -------------------------------------------------------------------------------

@dataclass(frozen=True)
class ClosureOutcome:
    organization: Organization
    pending_obligations: list


def request_closure(actor, organization_id, reason_code, confirm, password) -> ClosureOutcome:
    """Demande de fermeture (`POST closure/`, contrat L1-17 §3.1) : Administrateur principal effectif (`org.archive`,
    permise aussi sous suspension, QL-3), motif codé, `confirm` vrai (400 `{"confirm": …}`) et RESSAISIE du mot de passe
    (`close_organization`, 403 `reauthentication_failed`, limiteur `org_reauth`). Ordre : validation du corps,
    autorisation (non-membre, état, compte, rôle), ressaisie, puis, sous verrou, l'autorisation est refaite.
    Passe en `CLOSING` avec `closure_effective_at = maintenant + closure_delay_days` ; archive dans la même transaction si
    le délai est nul et qu'aucune obligation n'est ouverte, sinon l'organisation reste en `CLOSING` (finalisation par la
    commande, après le délai et sans obligation). Déjà `CLOSING` : 409 `closure_already_requested`."""
    if reason_code not in CLOSURE_REASONS:
        raise serializers.ValidationError({'reason_code': ["Choisissez un motif de fermeture valide."]})
    if confirm is not True:
        raise serializers.ValidationError({'confirm': ["Confirmez la fermeture de l'organisation."]})
    organization = _get_organization(organization_id)
    _authorize_member(actor, organization, 'org.archive')
    _require_reauthentication(actor, organization, confirm, password, REAUTH_CLOSE_ORGANIZATION)
    return _close(actor, organization_id, reason_code, reauth=True)


def _close(actor, organization_id, reason_code, reauth):
    """Noyau de la fermeture, SANS ressaisie (celle-ci est faite par `request_closure`, avant le verrou). Réservé à ce
    module et aux utilitaires de test."""
    delay_days = get_identity_settings().closure_delay_days
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(actor, organization, 'org.archive')
        if organization.lifecycle_status == capabilities.LIFECYCLE_CLOSING:
            raise OrganizationError(
                "La fermeture de cette organisation a déjà été demandée.", 'closure_already_requested',
            )
        now = timezone.now()
        effective_at = now + timedelta(days=delay_days)
        obligations = open_closure_obligations(organization)
        immediate = delay_days == 0 and not obligations
        _transition(
            organization, capabilities.LIFECYCLE_CLOSING, lifecycle.REASON_MEMBER_CLOSURE, actor,
            AUDIT_CLOSURE_REQUESTED,
            f"reason={reason_code}; effective_at={effective_at.isoformat()}" + ("; reauth=true" if reauth else ""),
            STATUS_REASON_CLOSING, effective_at=effective_at, extra_payload={'finalized_immediately': immediate},
        )
        if immediate:
            _archive(organization, lifecycle.REASON_MEMBER_CLOSURE, actor)
            return ClosureOutcome(organization, [])
        return ClosureOutcome(organization, obligations)


def cancel_closure(actor, organization_id) -> ClosureOutcome:
    """Annulation (`DELETE closure/`, contrat §3.2) : Administrateur principal effectif, sans ressaisie ; `CLOSING ->
    ACTIVE` (`closure_cancelled`). Hors `CLOSING` : 409 `closure_not_pending` (déjà archivée : `DENY_OBJECT_STATE`, par la
    garde). L'activité est constatée à cet instant (pas de dormance immédiate)."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(actor, organization, 'org.archive')
        if organization.lifecycle_status != capabilities.LIFECYCLE_CLOSING:
            raise OrganizationError("Aucune fermeture n'est en cours.", 'closure_not_pending')
        _transition(
            organization, capabilities.LIFECYCLE_ACTIVE, lifecycle.REASON_CLOSURE_CANCELLED, actor,
            AUDIT_CLOSURE_CANCELLED, "reason=closure_cancelled", STATUS_REASON_RESUMED, touch_activity=True,
        )
    return ClosureOutcome(organization, [])


def _finalize_closure(organization_id, now) -> bool:
    """Finalisation d'une fermeture échue par le cron : sous verrou, toujours `CLOSING`, échéance atteinte et AUCUNE
    obligation ouverte (relue). Renvoie vrai si l'organisation est archivée."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        if organization.lifecycle_status != capabilities.LIFECYCLE_CLOSING:
            return False
        if organization.closure_effective_at is not None and organization.closure_effective_at > now:
            return False
        if open_closure_obligations(organization):
            return False
        _archive(organization, lifecycle.REASON_MEMBER_CLOSURE, None)
    return True


# --- Dormance (D8) ------------------------------------------------------------------------------------------------

def resume_organization(actor, organization_id) -> Organization:
    """Confirme l'activité d'une organisation dormante (`POST resume/`, contrat §3.3) : capacité `org.confirm_activity`
    (administrateurs principaux et administrateurs ; bloquée par AUCUNE mesure ciblée, refusée sous suspension totale,
    fermeture et archivage). `DORMANT -> ACTIVE` (`resumed`), activité constatée à cet instant. Sinon 409
    `organization_not_dormant`."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(actor, organization, 'org.confirm_activity')
        if organization.lifecycle_status != capabilities.LIFECYCLE_DORMANT:
            raise OrganizationError("Cette organisation n'est pas dormante.", 'organization_not_dormant')
        _transition(
            organization, capabilities.LIFECYCLE_ACTIVE, lifecycle.REASON_RESUMED, actor, AUDIT_RESUMED,
            "reason=resumed", STATUS_REASON_RESUMED, touch_activity=True,
        )
    return organization


# --- Archivage par le personnel -----------------------------------------------------------------------------------

def archive_by_staff(staff, organization_id, reason_code) -> Organization:
    """Archivage par décision du personnel (permission `identity.archive_organization_staff`, motif codé fermé) depuis
    `ACTIVE`, `DORMANT` ou `CLOSING`. Conflit d'intérêts (ancien ou actuel membre, créateur) : `403 interest_conflict`,
    refus tracé hors transaction. Ne pose ni ne lève aucune restriction (D2). Autre état : 409
    `invalid_lifecycle_transition`."""
    _ensure_permission(staff, ARCHIVE_STAFF_PERMISSION, "Vous n'avez pas le droit d'archiver une organisation.")
    if reason_code not in STAFF_ARCHIVE_REASONS:
        raise serializers.ValidationError({'reason_code': ["Choisissez un motif d'archivage valide."]})
    parsed = parse_uuid(organization_id)
    known = Organization.objects.filter(pk=parsed).first() if parsed is not None else None
    _refuse_on_interest_conflict(staff, known, 'archive')
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _archive(organization, lifecycle.REASON_STAFF_DECISION, staff, ground=reason_code)
    return organization


# --- Activité (§6.5) ----------------------------------------------------------------------------------------------

def compute_last_activity(organization_ids) -> dict:
    """`{organisation: dernière activité}` pour un lot d'organisations (§6.5), en quelques requêtes par lot : maximum de la
    dernière modification de l'organisation, de la dernière transition de cycle de vie DÉCIDÉE PAR UNE PERSONNE (une
    transition du système, comme la dormance elle-même, n'est pas une activité), du dernier changement d'appartenance, de
    la dernière connexion d'un administrateur principal ou administrateur actif (`User.last_login`, tenu à jour par la
    connexion : `SIMPLE_JWT['UPDATE_LAST_LOGIN']`) et de la dernière activité d'offre du contexte
    (`marketplace.services.last_offer_activity_by_seller_context`). Lecture seule."""
    from apps.marketplace import services as marketplace_services  # import local : marketplace importe identity

    ids = list(organization_ids)
    activity = {}

    def merge(rows):
        for organization_id, value in rows:
            if value is not None and (organization_id not in activity or value > activity[organization_id]):
                activity[organization_id] = value

    merge(Organization.objects.filter(pk__in=ids).values_list('pk', 'updated_at'))
    merge(
        OrganizationLifecycleTransition.objects.filter(organization_id__in=ids, actor__isnull=False)
        .order_by().values_list('organization_id').annotate(last=Max('created_at'))
    )
    members = Membership.objects.filter(organization_id__in=ids).order_by().values_list('organization_id')
    merge(members.annotate(last=Max('joined_at')))
    merge(members.annotate(last=Max('ended_at')))
    merge(
        members.filter(
            status=Membership.STATUS_ACTIVE, role__in=(capabilities.ROLE_OWNER, capabilities.ROLE_ADMIN),
        ).annotate(last=Max('user__last_login'))
    )
    merge(marketplace_services.last_offer_activity_by_seller_context(CONTEXT_ORGANIZATION, ids).items())
    return activity


# --- Commande planifiée (§6.3, §10.4) -----------------------------------------------------------------------------

@dataclass
class LifecycleRunSummary:
    finalized: int = 0
    dormant: int = 0
    resumed: int = 0
    orphans_restricted: int = 0
    orphans_archived: int = 0
    governance_lifted: int = 0
    restorations_voided: int = 0
    name_changes_voided: int = 0
    errors: int = 0


def _batches(queryset):
    """Lots de 500 identifiants par ordre croissant (un lot ne dépend pas de l'écriture du précédent)."""
    last = None
    while True:
        page = queryset.order_by('pk')
        if last is not None:
            page = page.filter(pk__gt=last)
        ids = list(page.values_list('pk', flat=True)[:BATCH_SIZE])
        if not ids:
            return
        yield ids
        last = ids[-1]


def _guarded(summary, organization_id, operation):
    """Une organisation en échec n'arrête jamais le lot : l'erreur est comptée et journalisée SANS donnée personnelle
    (identifiant seulement). Renvoie le résultat de `operation` ou `None`."""
    try:
        return operation()
    except ContextDenied:
        return None  # organisation disparue entre la lecture et le verrou
    except Exception:  # noqa: BLE001
        summary.errors += 1
        logger.exception("Cycle de vie : échec sur l'organisation %s", organization_id)
        return None


def process_organization_lifecycle(now=None) -> LifecycleRunSummary:
    """Commande horaire, idempotente, par lots de 500 (ADR 0011 §6.3) : (1) finalisation des fermetures échues ;
    (2) activité puis dormance et sortie de dormance ; (3) organisations sans administrateur principal : archivage
    système, restriction système de publication, levée des restrictions de gouvernance revenues à l'ordre ; (4) demandes
    de restauration échues ou devenues sans objet -> `VOID` ; (5) demandes de changement de nom échues ou devenues sans objet
    -> `VOID` (L1-20-B5). Un délai nul désactive l'étape correspondante."""
    now = now or timezone.now()
    summary = LifecycleRunSummary()
    _step_finalize_closures(now, summary)
    _step_dormancy(now, summary)
    _step_orphans(now, summary)
    _step_restorations(now, summary)
    _step_name_changes(now, summary)
    return summary


def _step_finalize_closures(now, summary):
    from django.db.models import Q

    due = Organization.objects.filter(lifecycle_status=capabilities.LIFECYCLE_CLOSING).filter(
        Q(closure_effective_at__isnull=True) | Q(closure_effective_at__lte=now),
    )
    for ids in _batches(due):
        for organization_id in ids:
            if _guarded(summary, organization_id, lambda: _finalize_closure(organization_id, now)):
                summary.finalized += 1


def _step_restorations(now, summary):
    """Étape 4 (ADR 0011 §6.3) : demandes de restauration échues (durée `restoration_request_ttl_days`) ou dont l'organisation
    n'est plus archivée -> `VOID`. Import local : `restoration` importe ce module."""
    from . import restoration

    due = restoration.due_restoration_requests(now)
    for ids in _batches(due):
        for request_id in ids:
            if _guarded(summary, request_id, lambda: restoration.void_restoration_request(request_id, now)):
                summary.restorations_voided += 1


def _step_name_changes(now, summary):
    """Étape 5 (L1-20-B5) : demandes de changement de nom échues (`name_change_request_ttl_days`) ou dont l'organisation n'est
    plus exploitable -> `VOID`."""
    due = name_changes.due_name_change_requests(now)
    for ids in _batches(due):
        for request_id in ids:
            if _guarded(summary, request_id, lambda: name_changes.void_name_change_request(request_id, now)):
                summary.name_changes_voided += 1


def _step_dormancy(now, summary):
    days = get_identity_settings().dormancy_after_days
    if days <= 0:
        return
    cutoff = now - timedelta(days=days)
    candidates = Organization.objects.filter(
        lifecycle_status__in=(capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT),
    )
    for ids in _batches(candidates):
        activity = compute_last_activity(ids)
        for organization_id in ids:
            last = activity.get(organization_id)
            if last is None:
                continue
            outcome = _guarded(summary, organization_id, lambda: _apply_activity(organization_id, last, cutoff))
            if outcome == capabilities.LIFECYCLE_DORMANT:
                summary.dormant += 1
            elif outcome == capabilities.LIFECYCLE_ACTIVE:
                summary.resumed += 1


def _apply_activity(organization_id, last, cutoff):
    """Écrit la dernière activité (jamais en arrière) puis applique la dormance ou la sortie de dormance, sous verrou.
    Renvoie le nouvel état si une transition a eu lieu."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        if organization.lifecycle_status not in (capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT):
            return None
        if organization.last_activity_at is None or last > organization.last_activity_at:
            Organization.objects.filter(pk=organization.pk).update(last_activity_at=last)
            organization.last_activity_at = last
        known = organization.last_activity_at
        if organization.lifecycle_status == capabilities.LIFECYCLE_ACTIVE and known < cutoff:
            _transition(
                organization, capabilities.LIFECYCLE_DORMANT, lifecycle.REASON_DORMANCY, None, AUDIT_DORMANT,
                f"last_activity={known.date().isoformat()}", STATUS_REASON_DORMANT,
            )
            return capabilities.LIFECYCLE_DORMANT
        if (
            organization.lifecycle_status == capabilities.LIFECYCLE_DORMANT
            and known > organization.lifecycle_changed_at
        ):
            _transition(
                organization, capabilities.LIFECYCLE_ACTIVE, lifecycle.REASON_ACTIVITY_DETECTED, None, AUDIT_RESUMED,
                "reason=activity_detected", STATUS_REASON_RESUMED,
            )
            return capabilities.LIFECYCLE_ACTIVE
    return None


def _step_orphans(now, summary):
    settings_row = get_identity_settings()
    missing = Organization.objects.filter(
        primary_admin_state=Organization.PRIMARY_ADMIN_MISSING, primary_admin_missing_since__isnull=False,
    )
    archive_days, restrict_days = settings_row.orphan_archive_after_days, settings_row.orphan_restrict_after_days
    if archive_days > 0:
        due = missing.filter(
            lifecycle_status__in=(capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT),
            primary_admin_missing_since__lte=now - timedelta(days=archive_days),
        )
        for ids in _batches(due):
            for organization_id in ids:
                if _guarded(summary, organization_id, lambda: _archive_orphan(organization_id, now, archive_days)):
                    summary.orphans_archived += 1
    if restrict_days > 0:
        due = missing.filter(
            lifecycle_status__in=(
                capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT, capabilities.LIFECYCLE_CLOSING,
            ),
            primary_admin_missing_since__lte=now - timedelta(days=restrict_days),
        )
        for ids in _batches(due):
            for organization_id in ids:
                if _guarded(summary, organization_id, lambda: _restrict_orphan(organization_id)):
                    summary.orphans_restricted += 1
    _lift_restored_governance(summary)


def _archive_orphan(organization_id, now, archive_days) -> bool:
    """Archivage système d'une organisation toujours sans administrateur principal (relu sous verrou)."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        since = organization.primary_admin_missing_since
        if (
            organization.lifecycle_status not in (capabilities.LIFECYCLE_ACTIVE, capabilities.LIFECYCLE_DORMANT)
            or organization.primary_admin_state != Organization.PRIMARY_ADMIN_MISSING
            or since is None or since > now - timedelta(days=archive_days)
        ):
            return False
        _archive(organization, lifecycle.REASON_ORPHANED, None)
    return True


def _restrict_orphan(organization_id) -> bool:
    """Restriction système `PUBLICATION_BLOCK` (catégorie `governance`, action `REGULARIZE_GOVERNANCE`), idempotente : une
    restriction de gouvernance déjà en vigueur n'est pas doublée. Renvoie vrai si une restriction a été posée."""
    organization = Organization.objects.get(pk=organization_id)
    if OrganizationRestriction.objects.filter(
        organization=organization, source_type=OrganizationRestriction.SOURCE_GOVERNANCE,
        status=OrganizationRestriction.STATUS_ACTIVE,
    ).exists():
        return False
    impose_system_restriction(
        organization, capabilities.MEASURE_PUBLICATION_BLOCK, GOVERNANCE_CATEGORY,
        OrganizationRestriction.SOURCE_GOVERNANCE, required_action=OrganizationRestriction.ACTION_REGULARIZE_GOVERNANCE,
    )
    return True


def _lift_restored_governance(summary):
    """Lève les restrictions de gouvernance des organisations revenues à `OK` (Q17 : retour de l'administrateur principal)."""
    queryset = OrganizationRestriction.objects.filter(
        source_type=OrganizationRestriction.SOURCE_GOVERNANCE, status=OrganizationRestriction.STATUS_ACTIVE,
        organization__primary_admin_state=Organization.PRIMARY_ADMIN_OK,
    ).values_list('organization_id', flat=True).distinct()
    for organization_id in list(queryset):
        def lift(organization_id=organization_id):
            organization = Organization.objects.get(pk=organization_id)
            return lift_system_restrictions(
                organization, OrganizationRestriction.SOURCE_GOVERNANCE, LIFT_REASON_GOVERNANCE_RESTORED,
            )

        lifted = _guarded(summary, organization_id, lift)
        summary.governance_lifted += lifted or 0

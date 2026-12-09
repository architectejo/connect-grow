"""Vérification des organisations (KYB) : pièces et libellés précis (ADR 0006, A6, 4.3, 4.4 et 9.4).

Principes :
- AUCUN champ « vérifié » n'est stocké : les `verified_claims` et la synthèse sont calculés à la lecture
  depuis les pièces `VALIDE` et le tableau `OrganizationDocumentRequirement` (règle 11). Aucun plan, prix,
  rôle ou ajout de membre n'entre dans ce calcul (règles 2 et 3) : ce module ne reçoit aucun paramètre
  commercial.
- Seule la décision du personnel (`services.decide_kyc_document`) fait passer une pièce à `VALIDE`.
- Les fichiers restent dans le stockage privé ; aucune réponse de ce module ne contient d'URL de fichier.
- Les `details` d'audit ne contiennent que des UUID et des codes (jamais de nom, d'e-mail ni de téléphone).

Ce module est exposé par `identity.services` ; les autres domaines n'importent jamais ce sous-module.
"""
import logging
from collections import defaultdict
from typing import Iterable

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ErrorDetail

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_RELATION, ContextDenied
from apps.moderation.services import record_audit

from . import capabilities, name_changes
from .kyc_files import detect_kyc_file_type, sanitize_kyc_image, validate_kyc_file
from .models import KycDecision, KycDocument, Organization, OrganizationDocumentRequirement
from .organizations import OrganizationError, _authorize_member, _lock_organization

logger = logging.getLogger(__name__)

# Libellés précis (CDC §3.1, doc 07 §3) : chacun dit exactement ce qui a été vérifié, ni « sûre », ni
# « solvable », ni « recommandée ». Présentation seulement : les pièces EXIGÉES viennent de la base.
CLAIMS = {
    KycDocument.DOC_RCCM: (
        'RCCM_VERIFIED', "Existence juridique vérifiée (RCCM)",
        "L'existence légale de l'organisation a été contrôlée sur son extrait du registre du commerce (RCCM).",
    ),
    KycDocument.DOC_NIF: (
        'NIF_VERIFIED', "Identifiant fiscal vérifié (NIF)",
        "Le numéro d'impôt (NIF) de l'organisation a été contrôlé sur le document officiel.",
    ),
    KycDocument.DOC_ID_NATIONALE: (
        'NATIONAL_ID_VERIFIED', "Identification nationale vérifiée (Id.Nat.)",
        "L'identification nationale de l'organisation a été contrôlée sur le document officiel.",
    ),
    KycDocument.DOC_PIECE_GERANT: (
        'REPRESENTATIVE_VERIFIED', "Représentant légal vérifié",
        "L'identité du représentant légal a été contrôlée sur sa pièce d'identité.",
    ),
    KycDocument.DOC_ARRETE_ONG: (
        'NGO_DECREE_VERIFIED', "Arrêté d'enregistrement de l'ONG vérifié",
        "L'arrêté d'enregistrement de l'ONG a été contrôlé sur le document officiel.",
    ),
}
SUMMARY_LABEL = "Organisation vérifiée"

# État d'une pièce exigée qui n'a pas encore été déposée.
STATUS_MISSING = 'MANQUANTE'

DOC_TYPE_LABELS = dict(KycDocument.DOC_TYPE_CHOICES)


def _claim(document_type, verified_at, expires_at=None):
    code, label, scope = CLAIMS.get(
        document_type, (f'{document_type}_VERIFIED', f'{document_type} vérifié', "Pièce contrôlée par l'équipe de vérification."),
    )
    return {'code': code, 'label': label, 'scope': scope, 'verified_at': verified_at, 'expires_at': expires_at}


def valid_now_q():
    """Pièces dont le badge n'est pas expiré (sans expiration, ou expiration à venir)."""
    return Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())


def validity_months_for(org_type, document_type):
    """Durée de validité (mois) configurée pour cette pièce et ce type d'organisation, sinon `None`."""
    return OrganizationDocumentRequirement.objects.filter(
        org_type=org_type, document_type=document_type,
    ).values_list('validity_months', flat=True).first()


MAX_VALIDITY_MONTHS = 120


def set_requirement_validity(organization_type, document_type, months, *, actor=None):
    """Règle la durée de validité (mois) d'une pièce exigée ; `None` = sans expiration. Ne touche jamais au caractère
    exigé : l'exigence doit déjà exister. Idempotente (aucune écriture ni audit si la valeur est inchangée). Renvoie
    `True` si la valeur a changé. N'affecte que les décisions futures (les échéances déjà posées restent)."""
    if months is not None and (isinstance(months, bool) or not isinstance(months, int) or not 1 <= months <= MAX_VALIDITY_MONTHS):
        raise _field_error(
            'months', f"La durée doit être un nombre entier de mois entre 1 et {MAX_VALIDITY_MONTHS}, ou vide.", 'invalid',
        )
    with transaction.atomic():
        requirement = OrganizationDocumentRequirement.objects.select_for_update().filter(
            org_type=organization_type, document_type=document_type,
        ).first()
        if requirement is None:
            raise _field_error('document_type', "Cette pièce n'est pas exigée pour ce type d'organisation.", 'invalid_choice')
        if requirement.validity_months == months:
            return False
        previous = requirement.validity_months
        requirement.validity_months = months
        requirement.save(update_fields=['validity_months', 'updated_at'])
        record_audit(
            actor, 'KYC_VALIDITY_CHANGED', target=requirement,
            details=f"org_type={organization_type}; document_type={document_type}; old={previous}; new={months}",
        )
    return True


def _required_types_by_org_type(org_types) -> dict:
    required = defaultdict(list)
    rows = OrganizationDocumentRequirement.objects.filter(org_type__in=set(org_types)).order_by(
        'org_type', 'position', 'document_type',
    ).values_list('org_type', 'document_type')
    for org_type, document_type in rows:
        required[org_type].append(document_type)
    return required


def get_verification_summaries(org_ids: Iterable) -> dict:
    """Pour chaque organisation : `{'verified_claims': [...], 'summary': {'complete', 'label'}}`.

    Calculé à la lecture, par lot : une requête pour les organisations, une pour les exigences, une pour les
    pièces validées. Le libellé global n'existe que si TOUTES les pièces exigées sont validées ; il se lit
    toujours avec la liste `verified_claims` de la même réponse."""
    ids = list(dict.fromkeys(org_ids))
    if not ids:
        return {}
    org_types = dict(Organization.objects.filter(pk__in=ids).values_list('pk', 'org_type'))
    required = _required_types_by_org_type(org_types.values())
    validated = defaultdict(dict)  # org -> type -> (date de vérification la plus récente, expiration)
    # Un badge expiré ne compte plus (L1-02) : `expires_at` vide = sans expiration.
    rows = KycDocument.objects.filter(
        KycDocument.counting_q(), valid_now_q(), organization_id__in=ids, status=KycDocument.STATUS_VALIDE,
    ).values_list(
        'organization_id', 'document_type', 'reviewed_at', 'expires_at',
    )
    for org_id, document_type, reviewed_at, expires_at in rows:
        known = validated[org_id].get(document_type)
        if known is None or (reviewed_at is not None and (known[0] is None or reviewed_at > known[0])):
            validated[org_id][document_type] = (reviewed_at, expires_at)

    result = {}
    for org_id in ids:
        if org_id not in org_types:
            result[org_id] = {'verified_claims': [], 'summary': {'complete': False, 'label': None}}
            continue
        needed = required.get(org_types[org_id], [])
        proven = validated.get(org_id, {})
        # Seules les pièces actuellement exigées donnent un claim : une pièce hors exigences courantes n'est pas affichée.
        ordered = [t for t in needed if t in proven]
        complete = bool(needed) and all(t in proven for t in needed)
        result[org_id] = {
            'verified_claims': [_claim(t, *proven[t]) for t in ordered],
            'summary': {'complete': complete, 'label': SUMMARY_LABEL if complete else None},
        }
    return result


def get_verified_claims(org_ids: Iterable) -> dict:
    """`{org_id: [claims]}` : un claim par type de pièce validée (`code`, `label`, `verified_at`)."""
    return {org_id: data['verified_claims'] for org_id, data in get_verification_summaries(org_ids).items()}


def get_verification_state(organization) -> dict:
    """Bloc `verification` interne : claims, synthèse et état de chaque pièce exigée (jamais d'URL de fichier)."""
    data = get_verification_summaries([organization.pk])[organization.pk]
    latest = {}
    for doc in organization.kyc_documents.filter(KycDocument.counting_q()).order_by('-created_at'):
        latest.setdefault(doc.document_type, doc)
    requirements = []
    for document_type in _required_types_by_org_type([organization.org_type]).get(organization.org_type, []):
        doc = latest.get(document_type)
        claim = _claim(document_type, None)
        requirements.append({
            'document_type': document_type,
            'document_type_label': DOC_TYPE_LABELS.get(document_type, document_type),
            'claim_code': claim['code'],
            'claim_label': claim['label'],
            'status': doc.status if doc else STATUS_MISSING,
            'rejection_reason': doc.rejection_reason if doc and doc.status == KycDocument.STATUS_REFUSE else '',
        })
    return {**data, 'requirements': requirements}


# --- Pièces d'une organisation -----------------------------------------------------------------

def _field_error(field, message, code):
    return serializers.ValidationError({field: [ErrorDetail(message, code=code)]})


def _validate_input(document_type, file):
    if not isinstance(document_type, str) or document_type not in DOC_TYPE_LABELS:
        raise _field_error('document_type', "Type de pièce inconnu.", 'invalid_choice')
    if file is None or not hasattr(file, 'size'):
        raise _field_error('file', "Aucun fichier n'a été envoyé.", 'required')
    try:
        validate_kyc_file(file)
    except DjangoValidationError as exc:
        raise _field_error('file', exc.messages[0], exc.code or 'invalid')


def _audit(actor, action, document, organization, details):
    record_audit(
        actor, action, target=document, details=f"organization={organization.pk}; {details}",
        context=(CONTEXT_ORGANIZATION, organization.pk),
    )


# Détail des pièces (liste, motif de refus) : réservé aux rôles qui déposent les pièces (décision L1-01-B6, audit
# M2). Les autres membres ne voient que l'état agrégé (`get_organization_verification` sans motif).
KYB_DETAIL_CAPABILITY = 'org.verification_submit'


def list_kyb_documents(actor, organization_id):
    """Pièces de l'organisation (capacité `org.verification_submit`), de la plus récente à la plus ancienne."""
    organization, _ = _load_for_read(actor, organization_id, KYB_DETAIL_CAPABILITY)
    return organization.kyc_documents.order_by('-created_at', 'pk')


def _load_for_read(actor, organization_id, capability='org.view_internal'):
    """`(organisation, appartenance)` après autorisation."""
    try:
        organization = Organization.objects.get(pk=organization_id)
    except (Organization.DoesNotExist, ValueError, TypeError, DjangoValidationError):
        # Même refus qu'un non-membre : aucun oracle d'existence.
        raise ContextDenied(DENY_RELATION, "Vous n'êtes pas membre de cette organisation.")
    # Lecture permise aussi pour une organisation suspendue, en fermeture ou archivée (ADR 0006 T4 n°8) ; les écritures
    # (`submit`, `delete`) passent par la garde d'état.
    membership = _authorize_member(actor, organization, capability, state_exempt_read=True)
    return organization, membership


def get_organization_verification(actor, organization_id) -> dict:
    """Lecture de l'état de vérification (capacité `org.view_internal`). Le motif de refus (`rejection_reason`) n'est
    rendu qu'aux rôles qui ont `org.verification_submit` ; les autres reçoivent l'état agrégé, motif vide."""
    organization, membership = _load_for_read(actor, organization_id)
    state = get_verification_state(organization)
    if not capabilities.role_has_capability(membership.role, KYB_DETAIL_CAPABILITY):
        for item in state['requirements']:
            item['rejection_reason'] = ''
    return state


def _discard_file(stored_file):
    """Suppression best effort d'un fichier orphelin ; jamais d'exception (la base est déjà dans son état final)."""
    try:
        if stored_file and stored_file.name:
            stored_file.delete(save=False)
    except OSError:
        logger.exception("Suppression d'un fichier de pièce orphelin impossible.")


def submit_kyb_document(actor, organization_id, document_type, file, name_change_request_id=None) -> KycDocument:
    """Dépôt (ou remplacement) d'une pièce par un propriétaire ou un administrateur (`org.verification_submit`).

    Une pièce du même type en attente ou refusée est remplacée (ligne supprimée, son fichier part avec elle après
    validation de la transaction, trace d'audit) ; une pièce déjà validée ne se remplace pas (409). Les images
    JPEG et PNG sont ré-encodées sans métadonnées (EXIF, GPS) avant stockage ; les PDF restent tels quels.
    Si une erreur survient après l'écriture du fichier, celui-ci est supprimé avant de relancer l'erreur.

    `name_change_request_id` (L1-20-B5) : la pièce est un justificatif d'une demande de changement de nom ouverte de CETTE
    organisation (types `NAME_CHANGE_PROOF`, `RCCM`, `ARRETE_ONG`) ; elle n'est pas soumise aux pièces exigées, ne remplace
    jamais une pièce ordinaire, ne donne aucun badge avant l'aboutissement de la demande, et fait passer une demande en
    attente de pièces à l'examen (404 `name_change_request_not_found`, 409 `name_change_not_open`)."""
    attached = name_change_request_id not in (None, '')
    _validate_input(document_type, file)
    if attached and document_type not in KycDocument.NAME_CHANGE_DOC_TYPES:
        raise _field_error('document_type', "Ce type de pièce ne peut pas justifier un changement de nom.", 'invalid_choice')
    file_type = detect_kyc_file_type(file)
    stored = sanitize_kyc_image(file, file_type)
    document = None
    try:
        with transaction.atomic():
            organization = _lock_organization(organization_id)
            _authorize_member(actor, organization, 'org.verification_submit')
            name_request = None
            if attached:
                name_request = name_changes.lock_open_request(organization, name_change_request_id)
            else:
                required = OrganizationDocumentRequirement.objects.filter(org_type=organization.org_type)
                if not required.filter(document_type=document_type).exists():
                    raise _field_error(
                        'document_type', "Cette pièce n'est pas exigée pour ce type d'organisation.",
                        'document_type_not_required',
                    )
            existing = list(organization.kyc_documents.select_for_update())
            if attached:
                same_type = [
                    d for d in existing if d.document_type == document_type and d.name_change_request_id == name_request.pk
                ]
            else:
                held = name_changes.held_request_ids(organization)  # pièces d'une demande non aboutie : à part
                same_type = [d for d in existing if d.document_type == document_type and d.name_change_request_id not in held]
            if any(d.status == KycDocument.STATUS_VALIDE for d in same_type):
                raise OrganizationError("Cette pièce est déjà validée.", 'document_already_validated')
            if len(existing) - len(same_type) >= settings.KYC_MAX_DOCUMENTS_PER_PROFILE:
                raise OrganizationError(
                    "Nombre maximal de pièces atteint.", 'document_limit_reached', status.HTTP_400_BAD_REQUEST,
                )

            document = KycDocument(
                organization=organization, uploaded_by=actor, document_type=document_type, file=stored,
                name_change_request=name_request,
            )
            document.save()
            for old in same_type:
                _audit(actor, 'KYC_REPLACED', old, organization,
                       f"document_type={old.document_type}; old_status={old.status}")
                old.delete()
            _audit(
                actor, 'KYC_SUBMITTED', document, organization,
                f"document_type={document_type}" + (f"; name_change_request={name_request.pk}" if attached else ""),
            )
            if attached:
                name_changes.document_attached(actor, organization, name_request)
    except BaseException:
        if document is not None and getattr(document.file, '_committed', False):
            _discard_file(document.file)  # fichier réellement stocké, mais ligne annulée
        raise
    return document


def delete_kyb_document(actor, organization_id, document_id) -> None:
    """Suppression d'une pièce en attente ou refusée (`org.verification_submit`) ; 409 si validée.
    Le fichier est supprimé avec la ligne, après validation de la transaction."""
    with transaction.atomic():
        organization = _lock_organization(organization_id)
        _authorize_member(actor, organization, 'org.verification_submit')
        try:
            document = organization.kyc_documents.select_for_update().filter(pk=document_id).first()
        except (ValueError, TypeError, DjangoValidationError):
            document = None
        if document is None:
            raise OrganizationError("Pièce introuvable.", 'document_not_found', status.HTTP_404_NOT_FOUND)
        if document.status == KycDocument.STATUS_VALIDE:
            raise OrganizationError("Une pièce validée ne peut pas être supprimée.", 'document_validated')
        _audit(actor, 'KYC_DELETED', document, organization,
               f"document_type={document.document_type}; status={document.status}")
        document.delete()


# --- Badges publics et historique ---------------------------------------------------------------

def get_public_badges(organization_id):
    """Badges précis d'une organisation visible publiquement : libellé, portée, dates ; jamais de numéro ni de pièce.
    `None` si l'organisation n'est pas publique (404 côté vue, aucun oracle d'existence). Aucun badge global, aucun
    score : la liste peut être vide."""
    from .organization_reads import public_organizations_queryset

    try:
        organization = public_organizations_queryset({}).filter(pk=organization_id).first()
    except (ValueError, TypeError, DjangoValidationError):
        organization = None
    if organization is None:
        return None
    data = get_verification_summaries([organization.pk])[organization.pk]
    return {'organization_id': str(organization.pk), 'badges': data['verified_claims']}


def list_kyb_decisions(actor, organization_id):
    """Historique des décisions de l'organisation (capacité `org.verification_submit`), du plus récent au plus ancien."""
    organization, _ = _load_for_read(actor, organization_id, KYB_DETAIL_CAPABILITY)
    return organization.kyc_decisions.order_by('-created_at', 'pk')


def record_decision(document, decision, reason, reviewer, expires_at):
    """Ligne d'historique d'une décision (appelée par `decide_kyc_document`, dans sa transaction)."""
    return KycDecision.objects.create(
        organization_id=document.organization_id, document=document, document_type=document.document_type,
        decision=decision, reason=reason or '', decided_by=reviewer, expires_at=expires_at,
    )

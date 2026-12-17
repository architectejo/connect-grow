"""Utilitaires de TEST pour l'état des organisations (ADR 0011 §12) : placer une organisation dans un état sans passer
par l'API ni par une permission du personnel. Réservé aux tests ; chemin interne documenté : ils écrivent la ligne de
restriction ou la transition de cycle de vie par le noyau des services (`refresh_restriction_summary`,
`change_lifecycle`), de sorte que le résumé dénormalisé reste cohérent. Aucun audit ni événement."""
from django.utils import timezone

from . import capabilities, lifecycle, lifecycle_ops
from .models import (
    LEGAL_DOCUMENT_CGU, LEGAL_DOCUMENT_PRIVACY, LEGAL_TEXT_VERSIONS, OrganizationRestriction, RestrictionCategory,
)
from .restrictions import refresh_restriction_summary


def make_suspended(organization, measure=capabilities.MEASURE_FULL_SUSPENSION, category_code='other'):
    """Pose une restriction (suspension totale par défaut) et renvoie la restriction ; `organization` est mise à jour."""
    restriction = OrganizationRestriction.objects.create(
        organization=organization, measure=measure, category=RestrictionCategory.objects.get(code=category_code),
        disclosure=OrganizationRestriction.DISCLOSURE_LIMITED, starts_at=timezone.now(),
        source_type=OrganizationRestriction.SOURCE_STAFF,
    )
    refresh_restriction_summary(organization)
    return restriction


def lift_all(organization):
    """Lève toutes les restrictions en vigueur (test) et recalcule le résumé."""
    OrganizationRestriction.objects.filter(
        organization=organization, status=OrganizationRestriction.STATUS_ACTIVE,
    ).update(status=OrganizationRestriction.STATUS_LIFTED, lifted_at=timezone.now(), lift_reason='other')
    refresh_restriction_summary(organization)


def _move(organization, to_status, reason):
    organization.refresh_from_db()
    if organization.lifecycle_status != to_status:
        lifecycle.change_lifecycle(organization, to_status, reason)
    return organization


def make_archived(organization):
    return _move(organization, capabilities.LIFECYCLE_ARCHIVED, lifecycle.REASON_STAFF_DECISION)


def make_closing(organization):
    return _move(organization, capabilities.LIFECYCLE_CLOSING, lifecycle.REASON_MEMBER_CLOSURE)


def make_dormant(organization):
    return _move(organization, capabilities.LIFECYCLE_DORMANT, lifecycle.REASON_DORMANCY)


def set_org_status(organization_id, status):
    """Équivalent de l'ancien `Organization.objects.filter(pk=…).update(status=…)` des tests : `ACTIVE` (lève les
    restrictions, cycle de vie `ACTIVE`), `SUSPENDED` (suspension totale), `ARCHIVED` (cycle de vie archivé)."""
    from .models import Organization

    organization = Organization.objects.get(pk=organization_id)
    # Remplace l'état précédent (comme l'ancien statut unique) : on repart d'une organisation active sans restriction.
    lift_all(organization)
    Organization.objects.filter(pk=organization.pk).update(
        lifecycle_status=capabilities.LIFECYCLE_ACTIVE, lifecycle_reason='', closure_effective_at=None,
    )
    organization.refresh_from_db()
    if status == 'ACTIVE':
        pass
    elif status == 'SUSPENDED':
        make_suspended(organization)
    elif status == 'ARCHIVED':
        make_archived(organization)
    else:
        raise ValueError(status)
    return Organization.objects.get(pk=organization_id)


def new_org(status='ACTIVE', **fields):
    """`Organization.objects.create(**fields)` puis placement dans l'état demandé (ancien paramètre `status`)."""
    from .models import Organization

    organization = Organization.objects.create(**fields)
    if status != 'ACTIVE':
        set_org_status(organization.pk, status)
        organization.refresh_from_db()
    return organization


def archive_as_member(actor, organization_id):
    """Équivalent de l'ancien `archive_organization(actor, id)` des tests : fermeture demandée par un membre, sans la
    ressaisie du mot de passe (couverte par les tests de `request_closure`). Mêmes contrôles d'autorisation et d'état,
    même délai de fermeture (réglage `closure_delay_days`, 0 par défaut : archivage immédiat)."""
    return lifecycle_ops._close(actor, organization_id, 'other', reauth=False)


# Champs d'acceptation des textes légaux en vigueur, à joindre à toute inscription par l'API (ECA-04).
LEGAL_ACCEPTANCE_PAYLOAD = {
    'accepted_terms_version': LEGAL_TEXT_VERSIONS[LEGAL_DOCUMENT_CGU],
    'accepted_privacy_version': LEGAL_TEXT_VERSIONS[LEGAL_DOCUMENT_PRIVACY],
}

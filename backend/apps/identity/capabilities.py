"""Rôles, capacités et périmètres des organisations (ADR 0006, section 5, matrice figée ; amendée par ADR 0010
§4.1 : rôle `MEMBER`, périmètre).

Constantes pures : aucun import de modèle. La fonction de décision ne reçoit ni plan, ni prix, ni
droit commercial (règle 2) ; `is_staff` n'ouvre rien. Une capacité inconnue est une erreur de
programmation (`UnknownCapability`), pas un refus.

Modèle Rôle -> Permissions -> Périmètre (réponse du client Q21) : une appartenance porte UN rôle dans UN périmètre
(`Membership.scope_type`, `scope_id`). En V1 seul le périmètre `ORGANIZATION` (organisation entière) est actif ;
`CITY` et `UNIT` sont déclarés et refusés en écriture (ADR 0010, D3).

Points de lecture du rôle à réécrire le jour où une personne aura plusieurs rôles par organisation (table
`RoleAssignment`, ADR 0010 §4.8) : `organizations.get_active_role`, `sellers.get_user_context_roles`,
`organizations.count_active_owners`, `organizations.effective_owner_ids_by_organization` (et
`count_effective_owners`), `context_reads.get_organization_recipients` et `context_reads.get_active_members`,
`acting._membership_state`.
"""
import uuid
from typing import NamedTuple, Optional

from apps.common.contexts import (
    CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER, DENY_OBJECT_STATE, DENY_RELATION, DENY_SECURITY,
)

ROLE_OWNER = 'OWNER'
ROLE_ADMIN = 'ADMIN'
ROLE_EDITOR = 'EDITOR'
ROLE_ANALYST = 'ANALYST'
# « Simple membre » (Q22, Q23 ; ADR 0010 D2) : voit l'espace interne et l'équipe, peut partir, rien d'autre.
ROLE_MEMBER = 'MEMBER'
ROLES = (ROLE_OWNER, ROLE_ADMIN, ROLE_EDITOR, ROLE_ANALYST, ROLE_MEMBER)
ROLE_CHOICES = (
    (ROLE_OWNER, "Administrateur principal"),
    (ROLE_ADMIN, "Administrateur"),
    (ROLE_EDITOR, "Éditeur"),
    (ROLE_ANALYST, "Analyste"),
    (ROLE_MEMBER, "Membre"),
)

# Rang d'autorité : un acteur n'attribue jamais un rôle supérieur au sien (R10).
ROLE_RANK = {ROLE_OWNER: 4, ROLE_ADMIN: 3, ROLE_EDITOR: 2, ROLE_ANALYST: 1, ROLE_MEMBER: 0}

_ALL = frozenset(ROLES)
# Tous les rôles sauf `MEMBER` (moindre privilège : ni statistiques, ni offres internes ; ADR 0010 §4.1).
_NOT_MEMBER = frozenset({ROLE_OWNER, ROLE_ADMIN, ROLE_EDITOR, ROLE_ANALYST})
_OWNER_ADMIN = frozenset({ROLE_OWNER, ROLE_ADMIN})
_NOT_ANALYST = frozenset({ROLE_OWNER, ROLE_ADMIN, ROLE_EDITOR})
_OWNER = frozenset({ROLE_OWNER})

# Capacité détenue par tous les rôles (seule ouverte sur une organisation suspendue ou archivée) ; sert aussi à joindre
# toute l'équipe (notifications).
CAP_ORG_LEAVE = 'org.leave'

CAPABILITIES = {
    'org.view_internal': _ALL,
    CAP_ORG_LEAVE: _ALL,
    'org.edit_profile': _OWNER_ADMIN,
    'org.manage_members': _OWNER_ADMIN,
    'org.manage_roles': _OWNER_ADMIN,
    'org.archive': _OWNER,
    'org.verification_submit': _OWNER_ADMIN,
    # Demander un changement de nom (ADR 0011 D9, QD-5 : mêmes rôles que `org.verification_submit`) : permise sous
    # `PROFILE_EDIT_BLOCK` (c'est le remède d'un nom verrouillé) ; refusée sous suspension totale, fermeture et archivage.
    'org.request_name_change': _OWNER_ADMIN,
    # Lire le détail des restrictions de son organisation (ADR 0011 D4) : jamais bloquée par une mesure, permise sous
    # suspension, fermeture et archivage.
    'org.view_restrictions': _OWNER_ADMIN,
    # Confirmer l'activité d'une organisation dormante (ADR 0011 D8, QD-2) : bloquée par AUCUNE mesure ciblée (une
    # organisation au profil restreint doit pouvoir se réactiver) ; refusée sous suspension totale, fermeture et archivage.
    'org.confirm_activity': _OWNER_ADMIN,
    'offer.view_internal': _NOT_MEMBER,
    'offer.publish': _NOT_ANALYST,
    'offer.edit': _NOT_ANALYST,
    'offer.delete': _NOT_ANALYST,
    # Événements (ECA-06-S3) : mêmes rôles que les capacités `offer.*` empruntées auparavant. `event.publish` couvre la
    # création ; `event.check_in`, le contrôle des entrées et la vérification d'un billet.
    'event.view_internal': _NOT_MEMBER,
    'event.publish': _NOT_ANALYST,
    'event.edit': _NOT_ANALYST,
    'event.cancel': _NOT_ANALYST,
    'event.delete': _NOT_ANALYST,  # corbeille (ECA-06-S7)
    'event.check_in': _NOT_ANALYST,
    # Désigner et révoquer les contrôleurs d'un événement (ECA-06-S4). La désignation elle-même n'est pas un rôle : elle vit
    # dans `events` et ne remplace que le rôle au contrôle d'un événement (ADR 0006 §22.3).
    'event.manage_staff': _OWNER_ADMIN,
    # Emplois (ECA-09-S1) : mêmes rôles que les capacités empruntées auparavant (`offer.*`, et `contact.manage_channels`
    # pour les candidatures et les CV, données personnelles). `job.publish` couvre la création et la réouverture ;
    # `job.withdraw`, la fermeture, la dépublication et la suppression.
    'job.view_internal': _NOT_MEMBER,
    'job.publish': _NOT_ANALYST,
    'job.edit': _NOT_ANALYST,
    'job.withdraw': _NOT_ANALYST,
    'job.view_applications': _OWNER_ADMIN,
    'job.manage_applications': _OWNER_ADMIN,
    # Campagnes (ECA-11-S1) : mêmes rôles que `offer.view_internal` (lecture) et `org.edit_profile` (le reste).
    'campaign.view_internal': _NOT_MEMBER,
    'campaign.publish': _OWNER_ADMIN,
    'campaign.edit': _OWNER_ADMIN,
    'campaign.withdraw': _OWNER_ADMIN,
    'campaign.view_donors': _OWNER_ADMIN,
    'review.reply': _NOT_ANALYST,
    'contact.view_requesters': _NOT_ANALYST,
    'contact.manage_channels': _OWNER_ADMIN,
    'message.reply': _OWNER_ADMIN,
    'stats.view': _NOT_MEMBER,
}

# Contextes USER et PROVIDER : toutes les capacités « de contenu », aucune capacité `org.*`.
PERSONAL_CAPABILITIES = frozenset(name for name in CAPABILITIES if not name.startswith('org.'))


class UnknownCapability(LookupError):
    """Capacité absente de la matrice : erreur de programmation."""


def _check_capability(capability):
    if capability not in CAPABILITIES:
        raise UnknownCapability(capability)


def role_has_capability(role, capability) -> bool:
    _check_capability(capability)
    return role in CAPABILITIES[capability]


def capabilities_for_role(role) -> list:
    return sorted(name for name, roles in CAPABILITIES.items() if role in roles)


def capabilities_for_context(context_type, role=None) -> list:
    """Capacités d'un contexte : le titulaire d'un contexte personnel ou prestataire a toutes les
    capacités de contenu ; une organisation se règle par le rôle du membre."""
    if context_type in (CONTEXT_USER, CONTEXT_PROVIDER):
        return sorted(PERSONAL_CAPABILITIES)
    if context_type == CONTEXT_ORGANIZATION:
        return capabilities_for_role(role)
    raise ValueError(f"Type de contexte inconnu : {context_type}")


def context_has_capability(context_type, role, capability) -> bool:
    _check_capability(capability)
    if context_type in (CONTEXT_USER, CONTEXT_PROVIDER):
        return capability in PERSONAL_CAPABILITIES
    if context_type == CONTEXT_ORGANIZATION:
        return role in CAPABILITIES[capability]
    raise ValueError(f"Type de contexte inconnu : {context_type}")


def can_manage_role_of(actor_role, target_role) -> bool:
    """Un administrateur ne manipule que ADMIN, EDITOR, ANALYST, MEMBER ; seul un administrateur principal agit sur
    OWNER (R9)."""
    if actor_role == ROLE_OWNER:
        return True
    if actor_role == ROLE_ADMIN:
        return target_role != ROLE_OWNER
    return False


# --- Périmètre (ADR 0010 D3, §4.1) -----------------------------------------------------------------------------

SCOPE_ORGANIZATION = 'ORGANIZATION'
SCOPE_CITY = 'CITY'
SCOPE_UNIT = 'UNIT'
SCOPE_TYPES = (SCOPE_ORGANIZATION, SCOPE_CITY, SCOPE_UNIT)
SCOPE_CHOICES = (
    (SCOPE_ORGANIZATION, "Toute l'organisation"),
    (SCOPE_CITY, "Ville"),
    (SCOPE_UNIT, "Unité"),
)
# Seuls types acceptés en écriture en V1 ; `CITY` et `UNIT` sont réservés (étendre ce tuple ne demande aucune
# migration de schéma).
ACTIVE_SCOPE_TYPES = (SCOPE_ORGANIZATION,)


class Scope(NamedTuple):
    """Périmètre d'une appartenance ou d'un objet : `ORGANIZATION` (identifiant nul) ou `CITY`/`UNIT` + UUID."""

    type: str
    id: Optional[uuid.UUID] = None

    @classmethod
    def of(cls, scope_type, scope_id=None) -> 'Scope':
        """Périmètre normalisé (identifiant en `uuid.UUID`), pour que deux périmètres égaux soient comparés
        égaux quel que soit le format d'origine de l'identifiant (chaîne, UUID)."""
        if scope_id is not None and not isinstance(scope_id, uuid.UUID):
            scope_id = uuid.UUID(str(scope_id))
        return cls(scope_type, scope_id)


ORGANIZATION_SCOPE = Scope(SCOPE_ORGANIZATION, None)


def _normalize_scope(scope) -> Scope:
    """Périmètre bien formé, ou `ValueError` : `None` = organisation entière ; sinon couple (type connu, identifiant),
    identifiant nul si et seulement si le type est `ORGANIZATION` (même règle que la contrainte en base)."""
    if scope is None:
        return ORGANIZATION_SCOPE
    if not isinstance(scope, tuple) or len(scope) != 2 or scope[0] not in SCOPE_TYPES:
        raise ValueError(f"Périmètre mal formé : {scope!r}")
    normalized = Scope.of(*scope)
    if (normalized.type == SCOPE_ORGANIZATION) != (normalized.id is None):
        raise ValueError(f"Périmètre mal formé : {scope!r}")
    return normalized


def scope_covers(holder_scope, target_scope) -> bool:
    """Vrai si le périmètre détenu couvre le périmètre visé. `ORGANIZATION` couvre tout ; sinon il faut l'égalité
    (aucune hiérarchie d'unités en V1). `None` vaut organisation entière, des deux côtés. Un périmètre mal formé lève
    `ValueError` (les appelants d'autorisation passent par `scope_allows`, qui en fait un refus)."""
    holder = _normalize_scope(holder_scope)
    target = _normalize_scope(target_scope)
    if holder.type == SCOPE_ORGANIZATION:
        return True
    return holder == target


def scope_allows(holder_scope, capability, target_scope=None) -> bool:
    """Règle unique « le périmètre détenu permet d'exercer cette capacité sur ce périmètre visé » (ADR 0010 D3,
    fermée par défaut) : sans périmètre visé, la capacité s'exerce sur l'organisation entière, donc un périmètre
    `CITY` ou `UNIT` ne la couvre pas. Seule exception : `org.leave` (quitter sa propre appartenance ne vise aucun
    périmètre). Un périmètre visé mal formé est un refus, jamais une erreur."""
    if capability == CAP_ORG_LEAVE:
        return True
    try:
        return scope_covers(holder_scope, target_scope)
    except (ValueError, TypeError, AttributeError):
        return False


def can_delegate(actor_role, actor_scope, target_role, target_scope) -> bool:
    """Un acteur attribue (ou gère) `target_role` sur `target_scope` s'il peut gérer ce rôle (`can_manage_role_of`)
    ET si son périmètre couvre le périmètre visé : un administrateur limité à une branche ne crée pas un
    administrateur global (Q23). Ne reçoit ni plan ni droit commercial (règle 2)."""
    return can_manage_role_of(actor_role, target_role) and scope_covers(actor_scope, target_scope)


# --- Cycle de vie et restrictions d'une organisation (ADR 0011 §4.2) ---------------------------------------------

LIFECYCLE_ACTIVE = 'ACTIVE'
LIFECYCLE_DORMANT = 'DORMANT'
LIFECYCLE_CLOSING = 'CLOSING'
LIFECYCLE_ARCHIVED = 'ARCHIVED'
LIFECYCLE_ERASED = 'ERASED'
LIFECYCLE_STATUSES = (LIFECYCLE_ACTIVE, LIFECYCLE_DORMANT, LIFECYCLE_CLOSING, LIFECYCLE_ARCHIVED, LIFECYCLE_ERASED)
LIFECYCLE_CHOICES = (
    (LIFECYCLE_ACTIVE, "Active"),
    (LIFECYCLE_DORMANT, "Dormante"),
    (LIFECYCLE_CLOSING, "Fermeture en cours"),
    (LIFECYCLE_ARCHIVED, "Archivée"),
    (LIFECYCLE_ERASED, "Effacée"),
)
# Cycles de vie « opérationnels » : l'organisation accepte de nouvelles obligations et reste publique.
OPERATIONAL_LIFECYCLES = (LIFECYCLE_ACTIVE, LIFECYCLE_DORMANT)

MEASURE_FULL_SUSPENSION = 'FULL_SUSPENSION'
MEASURE_PUBLICATION_BLOCK = 'PUBLICATION_BLOCK'
MEASURE_PUBLIC_VISIBILITY_HIDDEN = 'PUBLIC_VISIBILITY_HIDDEN'
MEASURE_CONTACT_BLOCK = 'CONTACT_BLOCK'
MEASURE_MESSAGING_BLOCK = 'MESSAGING_BLOCK'
MEASURE_REVIEW_REPLY_BLOCK = 'REVIEW_REPLY_BLOCK'
MEASURE_TEAM_CHANGES_BLOCK = 'TEAM_CHANGES_BLOCK'
MEASURE_PROFILE_EDIT_BLOCK = 'PROFILE_EDIT_BLOCK'
MEASURES = (
    MEASURE_FULL_SUSPENSION, MEASURE_PUBLICATION_BLOCK, MEASURE_PUBLIC_VISIBILITY_HIDDEN, MEASURE_CONTACT_BLOCK,
    MEASURE_MESSAGING_BLOCK, MEASURE_REVIEW_REPLY_BLOCK, MEASURE_TEAM_CHANGES_BLOCK, MEASURE_PROFILE_EDIT_BLOCK,
)
MEASURE_CHOICES = (
    (MEASURE_FULL_SUSPENSION, "Suspension totale"),
    (MEASURE_PUBLICATION_BLOCK, "Publication bloquée"),
    (MEASURE_PUBLIC_VISIBILITY_HIDDEN, "Visibilité publique masquée"),
    (MEASURE_CONTACT_BLOCK, "Contact bloqué"),
    (MEASURE_MESSAGING_BLOCK, "Messagerie bloquée"),
    (MEASURE_REVIEW_REPLY_BLOCK, "Réponse aux avis bloquée"),
    (MEASURE_TEAM_CHANGES_BLOCK, "Changements d'équipe bloqués"),
    (MEASURE_PROFILE_EDIT_BLOCK, "Modification du profil bloquée"),
)
# Mesures qui retirent la visibilité publique de l'organisation et de ses offres.
PUBLIC_HIDING_MEASURES = (MEASURE_FULL_SUSPENSION, MEASURE_PUBLIC_VISIBILITY_HIDDEN)

# Capacités retirées aux MEMBRES par chaque mesure CIBLÉE (la suspension totale a sa propre règle, ci-dessous).
# Réduire l'exposition reste toujours permis : `offer.delete` et la mise en pause ne sont jamais retirées, ni
# `event.cancel`, `event.delete` et `job.withdraw` (ADR 0011 §19.2, ECA-CAP-J). `event.check_in` ne réduit pas l'exposition, mais reste permise : les billets déjà émis
# doivent pouvoir être honorés à l'entrée. `event.manage_staff` est retirée par le blocage des changements d'équipe
# (désigner donne un droit à une personne) ; `events` lit la liste et révoque avec `ignore_restrictions`.
MEASURE_BLOCKED_CAPABILITIES = {
    MEASURE_FULL_SUSPENSION: frozenset(),
    MEASURE_PUBLICATION_BLOCK: frozenset({
        'offer.publish', 'offer.edit', 'event.publish', 'event.edit', 'job.publish', 'job.edit',
    }),
    MEASURE_PUBLIC_VISIBILITY_HIDDEN: frozenset(),
    MEASURE_CONTACT_BLOCK: frozenset(),
    MEASURE_MESSAGING_BLOCK: frozenset({'message.reply'}),
    MEASURE_REVIEW_REPLY_BLOCK: frozenset({'review.reply'}),
    MEASURE_TEAM_CHANGES_BLOCK: frozenset({'org.manage_members', 'org.manage_roles', 'event.manage_staff'}),
    MEASURE_PROFILE_EDIT_BLOCK: frozenset({
        'org.edit_profile', 'campaign.publish', 'campaign.edit', 'campaign.withdraw', 'campaign.view_donors',
    }),
}
# Capacités qu'aucune mesure ciblée ne retire. Avec `MEASURE_BLOCKED_CAPABILITIES`, elles classent TOUTE capacité : un
# test échoue si une capacité nouvelle n'est dans aucune des deux tables.
UNRESTRICTABLE_CAPABILITIES = frozenset({
    'org.view_internal', CAP_ORG_LEAVE, 'org.archive', 'org.verification_submit', 'org.view_restrictions',
    'org.request_name_change', 'org.confirm_activity', 'offer.view_internal', 'offer.delete', 'contact.view_requesters',
    'contact.manage_channels', 'stats.view',
    'event.view_internal', 'event.cancel', 'event.delete', 'event.check_in',
    'job.view_internal', 'job.withdraw', 'job.view_applications', 'job.manage_applications', 'campaign.view_internal',
})

# Entrées d'un ACHETEUR ou d'un tiers vers une organisation (ADR 0011 §6.1, contrat L1-17 §5) et mesures qui les refusent.
# `contact` et `exchange` OUVRENT une conversation avec l'équipe : ils sont donc refusés aussi par `MESSAGING_BLOCK` ;
# `reveal` (numéro) ne dépend que de `CONTACT_BLOCK` ; `message` (nouveau message dans une conversation déjà ouverte, C5)
# ne dépend que de `MESSAGING_BLOCK`. Le refus est NEUTRE (`seller_contact_unavailable`) : jamais `DENY_RESTRICTION`.
CONTACT_KIND_CONTACT = 'contact'
CONTACT_KIND_REVEAL = 'reveal'
CONTACT_KIND_EXCHANGE = 'exchange'
CONTACT_KIND_MESSAGE = 'message'
CONTACT_KIND_BLOCKING_MEASURES = {
    CONTACT_KIND_CONTACT: frozenset({MEASURE_CONTACT_BLOCK, MEASURE_MESSAGING_BLOCK}),
    CONTACT_KIND_EXCHANGE: frozenset({MEASURE_CONTACT_BLOCK, MEASURE_MESSAGING_BLOCK}),
    CONTACT_KIND_REVEAL: frozenset({MEASURE_CONTACT_BLOCK}),
    CONTACT_KIND_MESSAGE: frozenset({MEASURE_MESSAGING_BLOCK}),
}

# Capacités qui restent exerçables selon l'état (avant toute restriction ciblée), par les rôles qui les détiennent.
CAPABILITIES_UNDER_SUSPENSION = frozenset({CAP_ORG_LEAVE, 'org.view_restrictions', 'org.archive'})
CAPABILITIES_BY_LIFECYCLE = {
    LIFECYCLE_ACTIVE: None,  # toutes
    LIFECYCLE_DORMANT: None,
    LIFECYCLE_CLOSING: frozenset({
        'org.view_internal', CAP_ORG_LEAVE, 'org.archive', 'org.view_restrictions', 'offer.view_internal', 'stats.view',
        'event.view_internal', 'job.view_internal', 'campaign.view_internal',
    }),
    LIFECYCLE_ARCHIVED: frozenset({CAP_ORG_LEAVE, 'org.view_restrictions'}),
    LIFECYCLE_ERASED: frozenset(),
}


class UnknownMeasure(ValueError):
    """Mesure absente de la liste fermée : erreur de programmation."""


def parse_measures(value) -> frozenset:
    """Ensemble de mesures depuis le résumé dénormalisé (`'A,B'`), une liste ou un ensemble. Une mesure inconnue lève
    `UnknownMeasure` (jamais ignorée en silence)."""
    if value is None or value == '':
        return frozenset()
    items = value.split(',') if isinstance(value, str) else list(value)
    measures = frozenset(item.strip() for item in items if item and item.strip())
    unknown = measures - set(MEASURES)
    if unknown:
        raise UnknownMeasure(sorted(unknown)[0])
    return measures


def format_measures(measures) -> str:
    """Résumé dénormalisé : codes triés, séparés par des virgules."""
    return ','.join(sorted(parse_measures(measures)))


def organization_gate(capability, lifecycle_status, measures):
    """Règle UNIQUE d'état d'une organisation pour un MEMBRE (ADR 0011 §4.2, contrôles 2 et 3 de l'ordre de
    l'organisation) : code de refus ou `None`. Suspension totale : `DENY_SECURITY` sauf capacités permises ; cycle de
    vie : `DENY_OBJECT_STATE` sauf capacités permises (`ERASED` : `DENY_RELATION`, plus aucune appartenance). N'examine
    NI le rôle, NI le périmètre, NI le compte, NI les mesures ciblées (contrôle 6, `restricted_capabilities`). Capacité,
    cycle de vie ou mesure inconnus : erreur de programmation."""
    _check_capability(capability)
    if lifecycle_status not in LIFECYCLE_STATUSES:
        raise ValueError(f"Cycle de vie inconnu : {lifecycle_status!r}")
    if lifecycle_status == LIFECYCLE_ERASED:
        return DENY_RELATION
    if MEASURE_FULL_SUSPENSION in parse_measures(measures) and capability not in CAPABILITIES_UNDER_SUSPENSION:
        return DENY_SECURITY
    allowed = CAPABILITIES_BY_LIFECYCLE[lifecycle_status]
    if allowed is not None and capability not in allowed:
        return DENY_OBJECT_STATE
    return None


def blocked_capabilities(measures) -> frozenset:
    """Capacités retirées par l'ensemble des mesures ciblées."""
    blocked = frozenset()
    for measure in parse_measures(measures):
        blocked |= MEASURE_BLOCKED_CAPABILITIES[measure]
    return blocked


def blocking_measure(capability, measures):
    """Première mesure ciblée (ordre alphabétique) qui retire cette capacité, sinon `None` (contrôle 6 de l'ordre,
    `lifecycle.restriction_denial`)."""
    _check_capability(capability)
    for measure in sorted(parse_measures(measures)):
        if capability in MEASURE_BLOCKED_CAPABILITIES[measure]:
            return measure
    return None


def _granted_in_scope(role, scope) -> list:
    holder = Scope.of(*scope) if isinstance(scope, tuple) else ORGANIZATION_SCOPE
    return [name for name in capabilities_for_role(role) if scope_allows(holder, name)]


def restricted_capabilities(role, scope, measures) -> list:
    """Capacités que le rôle et le périmètre donneraient mais que les seules mesures ciblées retirent (contrat L1-17
    §1.1, QD-1) : jamais une capacité que le rôle n'a pas, jamais un refus dû au cycle de vie ou à la suspension totale.
    Ordre alphabétique."""
    blocked = blocked_capabilities(measures)
    return [name for name in _granted_in_scope(role, scope) if name in blocked]


def exercisable_capabilities(role, scope, lifecycle_status, measures) -> list:
    """Capacités réellement exerçables : rôle, périmètre, cycle de vie, suspension et mesures ciblées appliqués (c'est
    la même règle que celle des routes). Ordre alphabétique."""
    blocked = blocked_capabilities(measures)
    return [
        name for name in _granted_in_scope(role, scope)
        if name not in blocked and organization_gate(name, lifecycle_status, measures) is None
    ]

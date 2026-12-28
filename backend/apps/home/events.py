"""Abonnés de `home` aux événements de domaine (ADR 0003) : retrait d'un contenu public => cache de l'accueil vidé.

Complément de l'expiration naturelle (60 s), pas une garantie. Aucun appel direct entre modules.
"""
from apps.platform_core.registry import subscribe

from . import services

ALL_CONTENT = ('posts', 'events', 'jobs', 'campaigns')


@subscribe('identity.seller_context_status_changed', name='home.invalidate_on_seller_status')
def invalidate_on_seller_status(event):
    services.invalidate(ALL_CONTENT)


@subscribe('identity.organization_lifecycle_changed', name='home.invalidate_on_organization_lifecycle')
def invalidate_on_organization_lifecycle(event):
    services.invalidate(ALL_CONTENT)


@subscribe('identity.organization_restriction_changed', name='home.invalidate_on_organization_restriction')
def invalidate_on_organization_restriction(event):
    services.invalidate(ALL_CONTENT)


@subscribe('events.event_cancelled', name='home.invalidate_on_event_cancelled')
def invalidate_on_event_cancelled(event):
    services.invalidate(('events',))


@subscribe('events.event_postponed', name='home.invalidate_on_event_postponed')
def invalidate_on_event_postponed(event):
    services.invalidate(('events',))


@subscribe('events.event_unlisted', name='home.invalidate_on_event_unlisted')
def invalidate_on_event_unlisted(event):
    services.invalidate(('events',))


@subscribe('events.event_photo_changed', name='home.invalidate_on_event_photo_changed')
def invalidate_on_event_photo_changed(event):
    services.invalidate(('events',))

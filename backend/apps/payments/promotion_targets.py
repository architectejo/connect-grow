"""Registre des cibles de promotion tenues par d'autres domaines (ECA-08) et des surfaces de diffusion.

`payments` ne lit ces cibles que par le `services.py` de leur domaine. Les offres et les organisations gardent leur
chemin propre dans `promotions_services` ; emplois et campagnes s'ajouteront ici (S4, S5)."""
from dataclasses import dataclass
from typing import Callable

from apps.events import services as events_services

from .models import Promotion

SURFACE_MARKETPLACE, SURFACE_EVENTS = 'marketplace', 'events'
# Une cible n'apparaît que sur sa surface.
SURFACES = {
    SURFACE_MARKETPLACE: (Promotion.TARGET_OFFER, Promotion.TARGET_ORGANIZATION),
    SURFACE_EVENTS: (Promotion.TARGET_EVENT,),
}


@dataclass(frozen=True)
class TargetKind:
    capability: str  # droit exigé à l'achat, en plus de la facturation
    feature: str  # interrupteur de `platform_core.features`
    read: Callable[[list], dict]  # ids -> {id: PromotionTargetInfo}, par lot
    missing_name: str


KINDS = {
    Promotion.TARGET_EVENT: TargetKind(
        capability='event.edit', feature='events', missing_name="Événement supprimé",
        read=lambda ids: events_services.get_promotion_targets(ids),
    ),
}

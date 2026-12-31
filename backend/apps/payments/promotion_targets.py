"""Registre des cibles de promotion tenues par d'autres domaines (ECA-08) et des surfaces de diffusion.

`payments` ne lit ces cibles que par le `services.py` de leur domaine. Les offres et les organisations gardent leur
chemin propre dans `promotions_services` ; les campagnes s'ajouteront ici (S5)."""
from dataclasses import dataclass
from typing import Callable

from apps.events import services as events_services
from apps.jobs import services as jobs_services

from .models import Promotion

SURFACE_MARKETPLACE, SURFACE_EVENTS, SURFACE_JOBS = 'marketplace', 'events', 'jobs'
# Une cible n'apparaît que sur sa surface.
SURFACES = {
    SURFACE_MARKETPLACE: (Promotion.TARGET_OFFER, Promotion.TARGET_ORGANIZATION),
    SURFACE_EVENTS: (Promotion.TARGET_EVENT,),
    SURFACE_JOBS: (Promotion.TARGET_JOB,),
}


@dataclass(frozen=True)
class TargetKind:
    capability: str  # droit exigé à l'achat, en plus de la facturation
    feature: str  # interrupteur de `platform_core.features`
    read: Callable[[list], dict]  # ids -> {id: PromotionTargetInfo}, par lot
    missing_name: str
    ended_text: str  # début de l'avis à l'acheteur quand la cible disparaît pour de bon


KINDS = {
    Promotion.TARGET_EVENT: TargetKind(
        capability='event.edit', feature='events', missing_name="Événement supprimé",
        ended_text="L'événement promu a été annulé ou supprimé",
        read=lambda ids: events_services.get_promotion_targets(ids),
    ),
    Promotion.TARGET_JOB: TargetKind(
        capability='job.edit', feature='jobs', missing_name="Offre d'emploi supprimée",
        ended_text="L'offre d'emploi promue a été supprimée",
        read=lambda ids: jobs_services.get_promotion_targets(ids),
    ),
}

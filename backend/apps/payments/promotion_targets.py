"""Registre des cibles de promotion tenues par d'autres domaines (ECA-08) et des surfaces de diffusion.

`payments` ne lit ces cibles que par le `services.py` de leur domaine. Les offres et les organisations gardent leur
chemin propre dans `promotions_services`."""
from dataclasses import dataclass
from typing import Callable

from apps.campaigns import services as campaigns_services
from apps.events import services as events_services
from apps.jobs import services as jobs_services
from apps.platform_core import features

from .models import Promotion, PromotionsSettings

SURFACE_MARKETPLACE, SURFACE_EVENTS, SURFACE_JOBS = 'marketplace', 'events', 'jobs'
SURFACE_CAMPAIGNS = 'campaigns'
# Une cible n'apparaît que sur sa surface.
SURFACES = {
    SURFACE_MARKETPLACE: (Promotion.TARGET_OFFER, Promotion.TARGET_ORGANIZATION),
    SURFACE_EVENTS: (Promotion.TARGET_EVENT,),
    SURFACE_JOBS: (Promotion.TARGET_JOB,),
    SURFACE_CAMPAIGNS: (Promotion.TARGET_CAMPAIGN,),
}


@dataclass(frozen=True)
class TargetKind:
    capability: str  # droit exigé à l'achat, en plus de la facturation
    feature: str  # interrupteur de `platform_core.features`
    read: Callable[[list], dict]  # ids -> {id: PromotionTargetInfo}, par lot
    missing_name: str
    ended_text: str  # début de l'avis à l'acheteur quand la cible disparaît pour de bon
    # Champ de `PromotionsSettings` qui ouvre la promotion de ce type, en plus de la rubrique ; vide : aucun.
    opening_setting: str = ''

    def is_open(self) -> bool:
        """La promotion de ce type est ouverte : à vérifier à l'achat, au rejeu, à la confirmation et à la diffusion."""
        if not features.is_enabled(self.feature):
            return False
        return not self.opening_setting or getattr(PromotionsSettings.get_solo(), self.opening_setting)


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
    Promotion.TARGET_CAMPAIGN: TargetKind(
        capability='campaign.edit', feature='campaigns', missing_name="Campagne supprimée",
        ended_text="La campagne promue est clôturée", opening_setting='campaign_promotions_enabled',
        read=lambda ids: campaigns_services.get_promotion_targets(ids),
    ),
}

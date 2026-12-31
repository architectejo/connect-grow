"""Forme commune des cibles de promotion (ECA-08-S3) : un domaine la rend par son `services.py`, `payments` la lit.

Aucun modèle ni logique : un simple contrat entre domaines."""
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class PromotionTargetInfo:
    id: uuid.UUID
    owner_context_type: str
    owner_context_id: uuid.UUID
    title: str
    image_url: Optional[str]
    city_id: Optional[uuid.UUID]
    commune_id: Optional[uuid.UUID]
    category_id: Optional[uuid.UUID]  # référentiel propre au domaine de la cible
    date: Optional[datetime]  # début (événement) ou échéance (emploi)
    is_promotable: bool  # public et ouvert maintenant
    is_ended: bool  # terminé sans retour possible
    is_removed: bool = False  # retiré par son propriétaire (corbeille ou suppression) : introuvable à l'achat

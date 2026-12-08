"""Localisation (L1-10, CDC §3.9) : consentement, positions arrondies, provenance des visiteurs.

Références vers les autres domaines par UUID, sans clé étrangère. Règle 10 : aucune position GPS précise n'est
stockée ni renvoyée ; les coordonnées d'une offre ou d'une organisation sont ramenées au centre d'une cellule de
grille (réglage `grid_km`) AVANT l'écriture.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

TARGET_OFFER = 'OFFER'
TARGET_ORGANIZATION = 'ORGANIZATION'
TARGET_CHOICES = ((TARGET_OFFER, "Offre"), (TARGET_ORGANIZATION, "Organisation"))


class GeoSettings(SingletonSettingsModel):
    """Réglages de localisation modifiables dans le back-office (règle 11). Ligne unique."""

    default_radius_km = models.FloatField(
        default=10.0, validators=[MinValueValidator(0.5), MaxValueValidator(500)],
        help_text="Rayon appliqué quand `radius_km` n'est pas fourni (km).",
    )
    max_radius_km = models.FloatField(
        default=50.0, validators=[MinValueValidator(0.5), MaxValueValidator(500)],
        help_text="Rayon maximal accepté ; une valeur supérieure est ramenée à ce plafond (km).",
    )
    grid_km = models.FloatField(
        default=0.5, validators=[MinValueValidator(0.1), MaxValueValidator(5)],
        help_text="Taille de la cellule d'arrondi des positions stockées (km).",
    )
    distance_step_km = models.FloatField(
        default=0.5, validators=[MinValueValidator(0.1), MaxValueValidator(5)],
        help_text="Pas d'arrondi de la distance affichée (km).",
    )
    provenance_min_count = models.PositiveIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(1000)],
        help_text="Visiteurs distincts minimum par zone pour afficher une provenance (CDC §3.9).",
    )
    max_candidates = models.PositiveIntegerField(
        default=2000, validators=[MinValueValidator(10), MaxValueValidator(20000)],
        help_text="Nombre maximal de positions candidates examinées par requête « près de moi ».",
    )

    class Meta:
        verbose_name = "Réglages de localisation"
        verbose_name_plural = "Réglages de localisation"

    def __str__(self):
        return "Réglages de localisation"


class GeoConsent(BaseModel):
    """Consentement explicite à la géolocalisation, par compte, révocable. Une ligne par compte (service)."""

    user_id = models.UUIDField(unique=True)
    granted = models.BooleanField(default=False)
    granted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Consentement {'accordé' if self.granted else 'non accordé'}"


class GeoPoint(BaseModel):
    """Position ARRONDIE (centre de cellule) d'une offre ou d'une organisation. Jamais exposée : seule la distance
    arrondie sort de l'API."""

    target_type = models.CharField(max_length=20, choices=TARGET_CHOICES)
    target_id = models.UUIDField()
    lat = models.FloatField()
    lng = models.FloatField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['target_type', 'target_id'], name='uniq_geo_point_target')]
        indexes = [models.Index(fields=['target_type', 'lat', 'lng'], name='geo_point_box')]


class ProvenanceVisit(BaseModel):
    """Un visiteur distinct, une zone, une cible. Le visiteur n'est connu que par une empreinte HMAC : aucune liste
    de visiteurs identifiés n'est lisible. Supprimée au retrait du consentement."""

    target_type = models.CharField(max_length=20, choices=TARGET_CHOICES)
    target_id = models.UUIDField()
    visitor_hash = models.CharField(max_length=64)
    city_id = models.UUIDField(null=True, blank=True)
    commune_id = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['target_type', 'target_id', 'visitor_hash'], name='uniq_provenance_visitor'),
        ]
        indexes = [models.Index(fields=['visitor_hash'], name='provenance_visitor')]

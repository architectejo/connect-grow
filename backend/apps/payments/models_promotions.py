"""Promotions « Sponsorisé » (L1-13) : achat d'une mise en avant pour une offre ou une organisation.

Une promotion n'est ACTIVE qu'après paiement confirmé par le fournisseur (règle 7). Son état est indépendant de
celui du paiement et du remboursement (règle 8). Elle ne modifie jamais le classement organique (règle 5) : les
emplacements sponsorisés sont une liste séparée, toujours libellée « Sponsorisé ». Catalogue et prix en base.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

from .models import money_field


class PromotionsSettings(SingletonSettingsModel):
    promotions_enabled = models.BooleanField(default=True)
    sponsored_every_n = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(2), MaxValueValidator(50)],
        help_text="Un emplacement sponsorisé au plus tous les N résultats organiques (5 = 1 sur 5).",
    )
    max_sponsored_per_page = models.PositiveSmallIntegerField(default=4, validators=[MaxValueValidator(10)])

    class Meta:
        verbose_name = "réglages des promotions"
        verbose_name_plural = "réglages des promotions"


class PromotionPackage(BaseModel):
    """Formule de promotion vendue (durée, prix par devise) : lignes de base, configurables (règle 11)."""

    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default='')
    duration_days = models.PositiveSmallIntegerField()
    is_active = models.BooleanField(default=True)
    is_demo = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return self.code


class PromotionPackagePrice(BaseModel):
    package = models.ForeignKey(PromotionPackage, on_delete=models.PROTECT, related_name='prices')
    currency = models.CharField(max_length=3)
    amount = money_field()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['package', 'currency'], name='uniq_package_currency')]


class Promotion(BaseModel):
    PENDING_PAYMENT, ACTIVE, EXPIRED, SUSPENDED, CANCELLED = 'PENDING_PAYMENT', 'ACTIVE', 'EXPIRED', 'SUSPENDED', 'CANCELLED'
    STATUSES = (PENDING_PAYMENT, ACTIVE, EXPIRED, SUSPENDED, CANCELLED)
    TARGET_OFFER, TARGET_ORGANIZATION = 'OFFER', 'ORGANIZATION'

    target_type = models.CharField(max_length=15)
    target_id = models.UUIDField()
    # Contexte propriétaire de la cible (qui achète) : sert à l'autorisation et à la liste « mes promotions ».
    owner_context_type = models.CharField(max_length=20)
    owner_context_id = models.UUIDField()
    buyer_id = models.UUIDField(db_index=True)
    package = models.ForeignKey(PromotionPackage, on_delete=models.PROTECT, related_name='promotions')
    package_code = models.CharField(max_length=50)
    duration_days = models.PositiveSmallIntegerField()
    currency = models.CharField(max_length=3)
    price_paid = money_field()
    # Ciblage (nul = toutes les villes / toutes les catégories) ; références par UUID vers `catalog`.
    city_id = models.UUIDField(null=True, blank=True)
    category_id = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=16, default=PENDING_PAYMENT)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    payment_id = models.UUIDField(null=True, blank=True, unique=True)
    idempotency_key = models.CharField(max_length=100)
    suspended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['buyer_id', 'idempotency_key'], name='uniq_promotion_buyer_key')]
        indexes = [
            models.Index(fields=['status', 'ends_at'], name='promo_status_ends'),
            models.Index(fields=['owner_context_type', 'owner_context_id'], name='promo_owner'),
            models.Index(fields=['target_type', 'target_id'], name='promo_target'),
        ]

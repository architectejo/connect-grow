"""Promotions « Sponsorisé » (L1-13) : achat d'une mise en avant pour une offre, une organisation, un événement, une offre
d'emploi ou une campagne de dons (vente des campagnes coupée par défaut).

Une promotion payée n'est ACTIVE qu'après paiement confirmé par le fournisseur (règle 7). Une promotion financée par
un crédit de plan (ECA-03 Q4) n'a AUCUN paiement : le droit qui porte le crédit a été payé à l'achat du plan. L'état
d'une promotion est indépendant de celui du paiement et du remboursement (règle 8). Elle ne modifie jamais le
classement organique (règle 5) : les emplacements sponsorisés sont une liste séparée, toujours libellée « Sponsorisé ».
Catalogue et prix en base.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

from .models import money_field


class PromotionsSettings(SingletonSettingsModel):
    promotions_enabled = models.BooleanField(default=True)
    campaign_promotions_enabled = models.BooleanField(
        default=False,
        help_text="Vente et diffusion des promotions de campagnes de dons. Ne pas activer tant que la revue « ONG "
                  "vérifiée » n'existe pas.",
    )
    sponsored_every_n = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(2), MaxValueValidator(50)],
        help_text="Un emplacement sponsorisé au plus tous les N résultats organiques (5 = 1 sur 5) ; en fin de liste si elle en compte moins.",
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
    duration_days = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True)
    is_demo = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)
    # Nombre de crédits de plan (`CAP-PROMO-CREDIT`) que coûte la formule ; vide = non finançable par crédit. Un
    # crédit est un NOMBRE de promotions, jamais une somme d'argent (règle 9). Jamais 0 : ce serait une promotion
    # offerte à tous, sans crédit.
    credit_cost = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)],
        help_text="Crédits de plan nécessaires pour financer cette formule. Vide : paiement uniquement.",
    )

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
    TARGET_OFFER, TARGET_ORGANIZATION, TARGET_EVENT, TARGET_JOB = 'OFFER', 'ORGANIZATION', 'EVENT', 'JOB'
    TARGET_CAMPAIGN = 'CAMPAIGN'
    FUNDING_PAYMENT, FUNDING_CREDIT = 'PAYMENT', 'CREDIT'
    FUNDINGS = (FUNDING_PAYMENT, FUNDING_CREDIT)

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
    price_paid = money_field()  # 0 pour une promotion à crédit : aucune somme n'a été demandée
    # Mode de financement, fixé à la création et jamais modifié.
    funding = models.CharField(max_length=10, default=FUNDING_PAYMENT)
    # Ciblage (nul = toutes les villes / communes / catégories) ; références par UUID vers `catalog`. Une commune impose
    # sa ville : `city_id` est toujours renseigné quand `commune_id` l'est (garanti en service).
    city_id = models.UUIDField(null=True, blank=True)
    commune_id = models.UUIDField(null=True, blank=True)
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


class PromotionCreditUse(BaseModel):
    """Crédit de plan consommé par une promotion (ECA-03 Q4, ADR 0012 D2). Ni monnaie ni solde (règle 9) : une ligne
    dit combien de crédits d'UN droit une promotion a pris. Une promotion qui coûte plus que le reste d'un droit prend
    sur plusieurs : une ligne par droit. Le crédit n'est ni transférable ni remboursable et expire avec son droit.
    Jamais supprimée ni réécrite, sauf `released_at` (restitution journalisée par le personnel)."""

    entitlement = models.ForeignKey('payments.Entitlement', on_delete=models.PROTECT, related_name='credit_uses')
    promotion = models.ForeignKey(Promotion, on_delete=models.PROTECT, related_name='credit_uses')
    amount = models.PositiveSmallIntegerField()  # nombre de crédits
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['promotion', 'entitlement'], name='uniq_promocredit_promo_ent')]
        indexes = [models.Index(fields=['entitlement', 'released_at'], name='promocredit_ent_released')]

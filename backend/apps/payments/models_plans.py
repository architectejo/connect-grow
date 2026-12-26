"""Plans et droits commerciaux (L1-11, ADR 0009 §5) : catalogue versionné, prix, achats, droits.

Règle 2 : un plan ouvre des CAPACITÉS mesurables (quotas, niveau d'analytics), jamais une permission ni une
vérification (règle 3). Règle 11 : produits, prix, quotas et durées sont des lignes de base, jamais du code.
Pas de type de limite « montant » (aucun crédit en monnaie : pas de portefeuille).
"""
from django.core.exceptions import ValidationError
from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

from .models import money_field


class Capability(BaseModel):
    LIMIT_BOOLEAN, LIMIT_COUNT, LIMIT_STORAGE, LIMIT_DURATION, LIMIT_LEVEL = 'BOOLEAN', 'COUNT', 'STORAGE', 'DURATION', 'LEVEL'
    LIMIT_TYPES = (LIMIT_BOOLEAN, LIMIT_COUNT, LIMIT_STORAGE, LIMIT_DURATION, LIMIT_LEVEL)

    code = models.CharField(max_length=40, unique=True)
    label = models.CharField(max_length=120)
    limit_type = models.CharField(max_length=10, choices=[(t, t) for t in LIMIT_TYPES])
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.code


class Product(BaseModel):
    FAMILY_PLAN, FAMILY_PASS = 'PLAN', 'PASS'

    code = models.CharField(max_length=50, unique=True)
    family = models.CharField(max_length=8, default=FAMILY_PLAN)
    is_free = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    # Données de démonstration : jamais vendables en production (voir `plans_services.is_purchasable`).
    is_demo = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return self.code


class ProductVersion(BaseModel):
    """Version publiée = lecture seule : tout changement de prix ou de quota crée une nouvelle version, un droit
    reste lié à la version achetée."""

    STATUS_DRAFT, STATUS_PUBLISHED, STATUS_RETIRED = 'DRAFT', 'PUBLISHED', 'RETIRED'

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='versions')
    version = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=10, default=STATUS_DRAFT)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default='')
    eligible_holder_types = models.JSONField(default=list)
    period_days = models.PositiveSmallIntegerField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['product', 'version'], name='uniq_product_version')]


class ProductVersionCapability(BaseModel):
    version = models.ForeignKey(ProductVersion, on_delete=models.PROTECT, related_name='capabilities')
    capability = models.ForeignKey(Capability, on_delete=models.PROTECT, related_name='+')
    limit_int = models.BigIntegerField(null=True, blank=True)
    unlimited = models.BooleanField(default=False)
    level_code = models.CharField(max_length=20, blank=True, default='')
    is_provisional = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['version', 'capability'], name='uniq_version_capability')]

    def clean(self):
        """Une ligne de type compte porte une limite ou « illimité » (sans l'une ni l'autre, le quota s'ouvrirait sans
        bruit : échec ouvert de la passerelle, ADR 0012 D1) et jamais de niveau (le rang se lit selon le type)."""
        super().clean()
        if not self.capability_id or self.capability.limit_type != Capability.LIMIT_COUNT:
            return
        errors = {}
        if not self.unlimited and self.limit_int is None:
            errors['limit_int'] = (
                "Indiquez une limite ou cochez « illimité » : une capacité de type compte en exige une.")
        if self.level_code:
            errors['level_code'] = "Une capacité de type compte n'a pas de niveau : laissez ce champ vide."
        if errors:
            raise ValidationError(errors)


class ProductPrice(BaseModel):
    version = models.ForeignKey(ProductVersion, on_delete=models.PROTECT, related_name='prices')
    currency = models.CharField(max_length=3)
    amount = money_field()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['version', 'currency'], name='uniq_version_currency')]


class HolderLock(BaseModel):
    """Verrou de service d'un titulaire (achats, activations) : `lock_row` incrémente `lock_seq`."""

    holder_type = models.CharField(max_length=20)
    holder_id = models.UUIDField()
    lock_seq = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['holder_type', 'holder_id'], name='uniq_holder_lock')]


class Purchase(BaseModel):
    """Acte commercial d'un plan : instantané du prix payé. État indépendant de celui du paiement."""

    OPEN, COMPLETED, CLOSED = 'OPEN', 'COMPLETED', 'CLOSED'

    holder_type = models.CharField(max_length=20)
    holder_id = models.UUIDField()
    buyer_id = models.UUIDField(db_index=True)
    product_version = models.ForeignKey(ProductVersion, on_delete=models.PROTECT, related_name='purchases')
    product_code = models.CharField(max_length=50)
    currency = models.CharField(max_length=3)
    price_paid = money_field()
    status = models.CharField(max_length=12, default=OPEN)
    close_reason = models.CharField(max_length=30, blank=True, default='')
    payment_id = models.UUIDField(null=True, blank=True, unique=True)  # UUID, sans clé étrangère (autre objet d'état)
    idempotency_key = models.CharField(max_length=100)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['buyer_id', 'idempotency_key'], name='uniq_purchase_buyer_key')]
        indexes = [models.Index(fields=['holder_type', 'holder_id', 'status'], name='purchase_holder_status')]


class Entitlement(BaseModel):
    PENDING, ACTIVE, SUSPENDED, EXPIRED, REVOKED = 'PENDING', 'ACTIVE', 'SUSPENDED', 'EXPIRED', 'REVOKED'

    holder_type = models.CharField(max_length=20)
    holder_id = models.UUIDField()
    product_version = models.ForeignKey(ProductVersion, on_delete=models.PROTECT, related_name='entitlements')
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, null=True, blank=True, related_name='entitlements')
    source = models.CharField(max_length=10, default='PURCHASE')
    status = models.CharField(max_length=10, default=PENDING)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['holder_type', 'holder_id', 'status'], name='ent_holder_status'),
            models.Index(fields=['status', 'expires_at'], name='ent_status_expires'),
        ]


class EntitlementHistory(BaseModel):
    """Historique en ajout seul des transitions d'un droit ; unique par (droit, source, statut cible) :
    la reprise d'un événement ne crée pas deux fois la même transition."""

    entitlement = models.ForeignKey(Entitlement, on_delete=models.PROTECT, related_name='history')
    from_status = models.CharField(max_length=10)
    to_status = models.CharField(max_length=10)
    reason = models.CharField(max_length=30, blank=True, default='')
    source_ref = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['entitlement', 'source_ref', 'to_status'], name='uniq_entitlement_history_ref',
        )]


class EntitlementsSettings(SingletonSettingsModel):
    """Réglages d'application des quotas (ADR 0012, D6 ; règle 11). Interrupteur global, éditable au back-office."""

    enforce_quotas = models.BooleanField(
        default=True,
        help_text="Si décoché, aucune limite de plan n'est appliquée (affichage informatif seulement). Les crédits "
                  "de promotion restent toujours décomptés.",
    )

    class Meta:
        verbose_name = "réglages des quotas"
        verbose_name_plural = "réglages des quotas"

"""Campagnes de financement des ONG et dons (DEMO-H, CDC §3.12).

Références vers les autres domaines : des UUID, sans clé étrangère (organisation, comptes, paiement).
États indépendants (règle 8) : campagne et don ont chacun leurs statuts ; le paiement et le remboursement restent
dans `payments`. Aucun champ de commission, de solde ni de séquestre (règles 6 et 9) : le don est reversé
directement à l'organisation par le fournisseur.
"""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.images import sanitize_uploaded_field, validate_image_pixels, validate_image_upload_size
from apps.common.models import BaseModel, SingletonSettingsModel

CURRENCY_CHOICES = (('USD', 'USD'), ('CDF', 'CDF'))


def default_suggested_usd():
    return ['5.00', '10.00', '25.00', '50.00']


def default_suggested_cdf():
    return ['5000.00', '10000.00', '25000.00', '50000.00']


def money_field(**kwargs):
    return models.DecimalField(max_digits=12, decimal_places=2, **kwargs)


class CampaignsSettings(SingletonSettingsModel):
    """Réglages et interrupteur des dons, modifiables dans le back-office (règle 11)."""

    donations_enabled = models.BooleanField(default=True, help_text="Interrupteur : acceptation des dons.")
    min_donation_usd = money_field(default=Decimal('1.00'), validators=[MinValueValidator(Decimal('0.01'))])
    min_donation_cdf = money_field(default=Decimal('2500.00'), validators=[MinValueValidator(Decimal('0.01'))])
    max_donation_usd = money_field(default=Decimal('5000.00'), validators=[MinValueValidator(Decimal('0.01'))])
    max_donation_cdf = money_field(default=Decimal('10000000.00'), validators=[MinValueValidator(Decimal('0.01'))])
    suggested_usd = models.JSONField(default=default_suggested_usd, help_text="Montants suggérés (USD), liste JSON.")
    suggested_cdf = models.JSONField(default=default_suggested_cdf, help_text="Montants suggérés (CDF), liste JSON.")
    max_pending_donations = models.PositiveSmallIntegerField(
        default=3, validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Dons en attente de paiement par compte et par campagne.",
    )

    class Meta:
        verbose_name = "réglages des campagnes et dons"
        verbose_name_plural = "réglages des campagnes et dons"

    def clean(self):
        """Un minimum au-dessus du maximum, ou des suggestions illisibles, fermeraient les dons sans le dire."""
        super().clean()
        errors = {}
        for currency in ('usd', 'cdf'):
            low, high = getattr(self, f'min_donation_{currency}'), getattr(self, f'max_donation_{currency}')
            if low is None or high is None:  # déjà refusé par le champ
                continue
            if low > high:
                errors[f'min_donation_{currency}'] = "Le don minimal dépasse le don maximal."
                continue
            if not self._valid_suggestions(getattr(self, f'suggested_{currency}'), low, high):
                errors[f'suggested_{currency}'] = (
                    "Liste de montants attendue, entre le don minimal et le don maximal, par exemple [\"5.00\", \"10.00\"].")
        if errors:
            raise ValidationError(errors)

    @staticmethod
    def _valid_suggestions(raw, low, high):
        if not isinstance(raw, list):
            return False
        try:
            return all(low <= Decimal(str(item)) <= high for item in raw)
        except InvalidOperation:  # texte illisible, ou « NaN » comparé
            return False

    def __str__(self):
        return "Réglages des campagnes et dons"


class Campaign(BaseModel):
    DRAFT = 'DRAFT'
    ACTIVE = 'ACTIVE'
    CLOSED = 'CLOSED'
    SUSPENDED = 'SUSPENDED'
    STATUS_CHOICES = ((DRAFT, "Brouillon"), (ACTIVE, "Active"), (CLOSED, "Clôturée"), (SUSPENDED, "Suspendue"))

    organization_id = models.UUIDField()
    created_by_id = models.UUIDField()
    title = models.CharField(max_length=150)
    description = models.TextField(max_length=5000)
    funds_use = models.TextField(max_length=1000)
    image = models.ImageField(
        upload_to='campaigns/', null=True, blank=True, validators=[validate_image_upload_size, validate_image_pixels],
    )
    goal_amount = money_field()
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    donations_enabled = models.BooleanField(default=True)  # interrupteur de la campagne
    published_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    suspended_at = models.DateTimeField(null=True, blank=True)
    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne : dons, clôture

    class Meta:
        ordering = ['ends_at', 'id']
        indexes = [
            models.Index(fields=['status', 'ends_at'], name='campaign_status_end'),
            models.Index(fields=['organization_id', 'status'], name='campaign_org_status'),
        ]

    def save(self, *args, **kwargs):
        self.image = sanitize_uploaded_field(self.image)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class Donation(BaseModel):
    """Don d'un compte à une campagne. Le paiement est un objet de `payments`, désigné par son UUID."""

    PENDING_PAYMENT = 'PENDING_PAYMENT'
    CONFIRMED = 'CONFIRMED'
    CANCELLED = 'CANCELLED'
    REFUNDED = 'REFUNDED'
    STATUS_CHOICES = (
        (PENDING_PAYMENT, "En attente de paiement"), (CONFIRMED, "Confirmé"), (CANCELLED, "Annulé"),
        (REFUNDED, "Remboursé"),
    )

    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name='donations')
    donor_id = models.UUIDField()
    amount = money_field()
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    is_anonymous = models.BooleanField(default=False)  # public seulement : la plateforme connaît toujours le donateur
    message = models.CharField(max_length=300, blank=True, default='')
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING_PAYMENT)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    payment_id = models.UUIDField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['donor_id', 'idempotency_key'], name='uniq_donation_key')]
        indexes = [
            models.Index(fields=['campaign', 'status'], name='donation_campaign_status'),
            models.Index(fields=['donor_id', 'created_at'], name='donation_donor'),
            models.Index(fields=['status', 'created_at'], name='donation_status_created'),
        ]

    def __str__(self):
        return f"Don {self.pk} {self.status}"

"""Abonnements aux services d'une organisation ou d'un prestataire (DEMO-H, CDC §3.11).

Références vers les autres domaines : des UUID, sans clé étrangère (propriétaire, abonné, paiement).
États indépendants (règle 8) : formule, abonnement, période payée (`SubscriptionCharge`), paiement et remboursement
ont chacun leurs statuts. Aucun prélèvement automatique : un renouvellement est un NOUVEAU paiement demandé par
l'abonné (une nouvelle période). Aucun champ de commission ni de solde (règles 6 et 9).
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.common.models import BaseModel, SingletonSettingsModel

OWNER_CHOICES = ((CONTEXT_ORGANIZATION, "Organisation"), (CONTEXT_PROVIDER, "Prestataire individuel"))
CURRENCY_CHOICES = (('USD', 'USD'), ('CDF', 'CDF'))

MONTHLY = 'MONTHLY'
QUARTERLY = 'QUARTERLY'
ANNUAL = 'ANNUAL'
PERIOD_CHOICES = ((MONTHLY, "Mensuelle"), (QUARTERLY, "Trimestrielle"), (ANNUAL, "Annuelle"))
PERIOD_MONTHS = {MONTHLY: 1, QUARTERLY: 3, ANNUAL: 12}


class SubscriptionsSettings(SingletonSettingsModel):
    """Réglages et interrupteur des abonnements, modifiables dans le back-office (règle 11)."""

    subscriptions_enabled = models.BooleanField(default=True, help_text="Interrupteur : souscription et renouvellement.")
    reminder_first_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(2), MaxValueValidator(60)],
        help_text="Premier rappel avant l'échéance ; ouvre aussi la fenêtre de renouvellement.",
    )
    reminder_second_days = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(30)], help_text="Second rappel avant l'échéance.",
    )
    grace_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(0), MaxValueValidator(90)],
        help_text="Délai de grâce après l'échéance, avant l'expiration de l'abonnement.",
    )
    max_plans_per_owner = models.PositiveSmallIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(100)],
    )

    class Meta:
        verbose_name = "réglages des abonnements"
        verbose_name_plural = "réglages des abonnements"

    def __str__(self):
        return "Réglages des abonnements"


class SubscriptionPlan(BaseModel):
    """Formule d'abonnement : ce que propose un prestataire ou une organisation (prix récurrent, jamais un pourcentage)."""

    owner_context_type = models.CharField(max_length=20, choices=OWNER_CHOICES)
    owner_context_id = models.UUIDField()
    created_by_id = models.UUIDField()
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=1000, blank=True, default='')
    price = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    period = models.CharField(max_length=10, choices=PERIOD_CHOICES, default=MONTHLY)
    is_active = models.BooleanField(default=True)
    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne : souscriptions concurrentes

    class Meta:
        ordering = ['price', 'created_at', 'id']
        indexes = [models.Index(fields=['owner_context_type', 'owner_context_id'], name='subplan_owner')]

    def __str__(self):
        return f"{self.name} ({self.price} {self.currency}, {self.period})"


class Subscription(BaseModel):
    PENDING_PAYMENT = 'PENDING_PAYMENT'
    ACTIVE = 'ACTIVE'
    PAST_DUE = 'PAST_DUE'
    EXPIRED = 'EXPIRED'
    CANCELLED = 'CANCELLED'
    STATUS_CHOICES = (
        (PENDING_PAYMENT, "En attente de paiement"), (ACTIVE, "Actif"), (PAST_DUE, "En retard"),
        (EXPIRED, "Expiré"), (CANCELLED, "Résilié"),
    )
    LIVE_STATUSES = (PENDING_PAYMENT, ACTIVE, PAST_DUE)

    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name='subscriptions')
    subscriber_id = models.UUIDField()
    # Conditions figées le jour de la souscription (le prix et la devise de la formule ne changent plus ensuite).
    price = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    period = models.CharField(max_length=10, choices=PERIOD_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING_PAYMENT)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    reminded_first_at = models.DateTimeField(null=True, blank=True)   # une fois par période
    reminded_second_at = models.DateTimeField(null=True, blank=True)  # une fois par période
    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne : paiements, résiliation, échéances

    class Meta:
        indexes = [
            models.Index(fields=['subscriber_id', 'created_at'], name='sub_subscriber'),
            models.Index(fields=['plan', 'status'], name='sub_plan_status'),
            models.Index(fields=['status', 'current_period_end'], name='sub_status_end'),
        ]

    def __str__(self):
        return f"Abonnement {self.pk} {self.status}"


class SubscriptionCharge(BaseModel):
    """Période payée (ou à payer) : l'objet payé désigné par `payments`. La première est créée à la souscription ;
    chaque renouvellement en crée une nouvelle à la demande de l'abonné. Les dates de la période ne sont fixées qu'à
    la confirmation du paiement."""

    PENDING_PAYMENT = 'PENDING_PAYMENT'
    PAID = 'PAID'
    CANCELLED = 'CANCELLED'
    REFUNDED = 'REFUNDED'
    STATUS_CHOICES = (
        (PENDING_PAYMENT, "En attente de paiement"), (PAID, "Payée"), (CANCELLED, "Annulée"), (REFUNDED, "Remboursée"),
    )

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name='charges')
    subscriber_id = models.UUIDField()
    sequence = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING_PAYMENT)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    payment_id = models.UUIDField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['subscriber_id', 'idempotency_key'], name='uniq_subcharge_key'),
            models.UniqueConstraint(fields=['subscription', 'sequence'], name='uniq_subcharge_sequence'),
        ]
        indexes = [models.Index(fields=['status', 'created_at'], name='subcharge_status_created')]

    def __str__(self):
        return f"Période {self.sequence} de {self.subscription_id} {self.status}"

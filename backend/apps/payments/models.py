"""Module `payments` (L1-12, ADR 0009) : moteur de paiement GÉNÉRIQUE.

Ce fichier ne connaît ni plan, ni promotion, ni billet : l'objet payé est opaque (`purpose_type`,
`purpose_id`). Il n'y a ni portefeuille, ni séquestre, ni solde, ni taux de commission (règles 6 et 9).
Aucune clé étrangère hors du domaine : l'utilisateur est un UUID, pour que les écritures financières
survivent à un compte supprimé. Montants : `Decimal`, devise toujours stockée avec le montant.

Les modèles des plans (`models_plans`) et des promotions (`models_promotions`) vivent dans la même app tant que
`INSTALLED_APPS` n'est pas libre (démo) ; ils sont importés en bas de ce fichier. Dépendance à sens unique :
ce fichier n'importe jamais ces deux modules.
"""
import secrets

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

from . import states

_BASE32 = 'ABCDEFGHJKMNPQRSTVWXYZ23456789'


def money_field(**kwargs):
    return models.DecimalField(max_digits=12, decimal_places=2, **kwargs)


def new_public_reference():
    return 'PAY-' + ''.join(secrets.choice(_BASE32) for _ in range(8))


def new_refund_reference():
    return 'RFD-' + ''.join(secrets.choice(_BASE32) for _ in range(8))


class PaymentsSettings(SingletonSettingsModel):
    """Réglages du back-office (règle 11). Aucun champ de taux : la plateforme ne prélève aucune commission."""

    payments_enabled = models.BooleanField(default=True)
    payment_window_minutes = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(5), MaxValueValidator(1440)],
        help_text="Durée pendant laquelle un paiement en attente peut encore être confirmé.",
    )
    webhook_tolerance_seconds = models.PositiveSmallIntegerField(default=300)
    refund_four_eyes = models.BooleanField(
        default=True, help_text="Un remboursement doit être approuvé par une autre personne que son demandeur.",
    )
    fee_passthrough = models.BooleanField(
        default=False, help_text="Afficher les frais du fournisseur à l'acheteur (sinon 0). Jamais un pourcentage plateforme.",
    )

    class Meta:
        verbose_name = "réglages des paiements"
        verbose_name_plural = "réglages des paiements"


class PurposeSwitch(BaseModel):
    """Interrupteur par type d'objet payé (`plan`, `promotion`…)."""

    purpose_type = models.CharField(max_length=30, unique=True)
    enabled = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.purpose_type} ({'actif' if self.enabled else 'éteint'})"


class Payment(BaseModel):
    STATUS_CHOICES = tuple((s, s) for s in states.PAYMENT_STATUSES)

    public_reference = models.CharField(max_length=20, unique=True, default=new_public_reference)
    idempotency_key = models.CharField(max_length=100)
    request_fingerprint = models.CharField(max_length=64)
    payer_id = models.UUIDField(db_index=True)
    payer_context_type = models.CharField(max_length=20)
    payer_context_id = models.UUIDField()
    purpose_type = models.CharField(max_length=30)
    purpose_id = models.UUIDField()
    beneficiary_type = models.CharField(max_length=20, default='platform')
    beneficiary_id = models.UUIDField(null=True, blank=True)
    item_amount = money_field()
    provider_fee = money_field(default=0)
    total_amount = money_field()
    currency = models.CharField(max_length=3)
    method = models.CharField(max_length=20)
    msisdn_last4 = models.CharField(max_length=4, blank=True, default='')
    provider = models.CharField(max_length=30)
    provider_reference = models.CharField(max_length=100, null=True, blank=True, unique=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=states.INITIATED)
    status_reason = models.CharField(max_length=40, blank=True, default='')
    expires_at = models.DateTimeField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    lock_seq = models.PositiveIntegerField(default=0)

    class Meta:
        permissions = [
            ('view_finance_dashboard', "Peut consulter le tableau de bord finance"),
            ('export_finance', "Peut exporter les journaux financiers (CSV)"),
        ]
        constraints = [models.UniqueConstraint(fields=['payer_id', 'idempotency_key'], name='uniq_payment_payer_key')]
        indexes = [
            models.Index(fields=['status', 'expires_at'], name='pay_status_expires'),
            models.Index(fields=['payer_id', 'created_at'], name='pay_payer_created'),
            models.Index(fields=['purpose_type', 'purpose_id'], name='pay_purpose'),
        ]

    @property
    def is_final(self):
        return self.status in states.FINAL_STATUSES

    def __str__(self):
        return f"{self.public_reference} {self.status}"


class Refund(BaseModel):
    """Remboursement : objet DISTINCT du paiement, qui n'est jamais modifié par lui (règle 8)."""

    SOURCE_SYSTEM = 'SYSTEM'
    SOURCE_STAFF = 'STAFF'
    SOURCE_MODULE = 'MODULE'  # demandé par un module, en attente d'approbation (aucun envoi automatique)

    public_reference = models.CharField(max_length=20, unique=True, default=new_refund_reference)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='refunds')
    amount = money_field()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=16, default=states.R_REQUESTED)
    reason_code = models.CharField(max_length=30)
    notes = models.TextField(blank=True, default='', max_length=1000)
    source = models.CharField(max_length=8, default=SOURCE_STAFF)
    requested_by_id = models.UUIDField(null=True, blank=True)
    approved_by_id = models.UUIDField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100, unique=True)
    provider_refund_reference = models.CharField(max_length=100, null=True, blank=True, unique=True)
    failure_reason = models.CharField(max_length=40, blank=True, default='')

    def __str__(self):
        return f"{self.public_reference} {self.status}"


class ProviderEvent(BaseModel):
    """Notification authentique du fournisseur (signature vérifiée). L'unicité de l'identifiant fournisseur
    fait l'idempotence. Un événement rejeté (signature invalide) n'est jamais stocké (ADR 0009, D14)."""

    KIND_PAYMENT = 'PAYMENT'
    KIND_REFUND = 'REFUND'

    provider = models.CharField(max_length=30)
    provider_event_id = models.CharField(max_length=100)
    kind = models.CharField(max_length=12)
    merchant_reference = models.CharField(max_length=20, blank=True, default='')
    provider_reference = models.CharField(max_length=100, blank=True, default='')
    payload = models.JSONField(default=dict)  # liste blanche : jamais de numéro, de secret ni d'en-tête
    outcome = models.CharField(max_length=24, blank=True, default='')
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, null=True, blank=True, related_name='events')
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, null=True, blank=True, related_name='events')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'provider_event_id'], name='uniq_provider_event')]


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise LedgerImmutable("Le journal financier est immuable.")

    def delete(self):
        raise LedgerImmutable("Le journal financier est immuable.")


class LedgerImmutable(Exception):
    pass


class LedgerEntry(BaseModel):
    """Journal d'événements financiers en ajout seul (sans compte, sans solde). Une correction est une
    nouvelle entrée `compensates=<id>`. L'`id` est l'identifiant de transition (`transition_id`)."""

    entity_type = models.CharField(max_length=12)  # PAYMENT, REFUND, CASE
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='ledger')
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, null=True, blank=True, related_name='ledger')
    from_status = models.CharField(max_length=24, blank=True, default='')
    to_status = models.CharField(max_length=24, blank=True, default='')
    amount = money_field()
    currency = models.CharField(max_length=3)
    source = models.CharField(max_length=16)  # WEBHOOK, RECONCILIATION, EXPIRATION, USER, SYSTEM, STAFF
    reason_code = models.CharField(max_length=40, blank=True, default='')
    provider_reference = models.CharField(max_length=100, blank=True, default='')
    provider_event = models.ForeignKey(ProviderEvent, on_delete=models.PROTECT, null=True, blank=True)
    compensates = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True)

    objects = ImmutableQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise LedgerImmutable("Une entrée du journal ne se modifie pas : ajouter une entrée de correction.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise LedgerImmutable("Le journal financier est immuable.")


class ReconciliationRun(BaseModel):
    provider = models.CharField(max_length=30)
    run_date = models.DateField()
    status = models.CharField(max_length=12, default='RUNNING')  # RUNNING, COMPLETED, FAILED
    finished_at = models.DateTimeField(null=True, blank=True)
    local_count = models.PositiveIntegerField(default=0)
    provider_count = models.PositiveIntegerField(default=0)
    cases_opened = models.PositiveIntegerField(default=0)
    error_code = models.CharField(max_length=40, blank=True, default='')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['provider', 'run_date'], name='uniq_reconciliation_run')]


class ReconciliationCase(BaseModel):
    """Écart à examiner par le personnel. `dedup_key` rend l'ouverture idempotente."""

    run = models.ForeignKey(ReconciliationRun, on_delete=models.SET_NULL, null=True, blank=True, related_name='cases')
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, null=True, blank=True, related_name='cases')
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, null=True, blank=True, related_name='cases')
    case_type = models.CharField(max_length=32)
    status = models.CharField(max_length=10, default='OPEN')  # OPEN, RESOLVED
    dedup_key = models.CharField(max_length=120, unique=True)
    detail_code = models.CharField(max_length=40, blank=True, default='')
    resolved_by_id = models.UUIDField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_code = models.CharField(max_length=30, blank=True, default='')
    notes = models.TextField(blank=True, default='', max_length=1000)

    class Meta:
        indexes = [models.Index(fields=['status', 'created_at'], name='case_status_created')]


class FakeProviderEntry(BaseModel):
    """« État distant » du faux fournisseur (interrogation de statut, relevé journalier). Table vide hors
    développement ; jamais lue par le code de production des paiements."""

    merchant_reference = models.CharField(max_length=20)
    provider_reference = models.CharField(max_length=100, unique=True)
    kind = models.CharField(max_length=10, default='PAYMENT')  # PAYMENT, REFUND
    amount = money_field()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=12)  # SUCCESS, FAILED, PENDING
    scenario = models.CharField(max_length=20, blank=True, default='')
    deliveries_planned = models.PositiveSmallIntegerField(default=0)  # nombre d'envois de webhook à faire
    deliveries_done = models.PositiveSmallIntegerField(default=0)
    webhook_amount = money_field(null=True, blank=True)  # montant annoncé par le webhook (scénario d'écart)
    statement_date = models.DateField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['merchant_reference'], name='fake_merchant_ref')]


# Modèles des objets payés (même app, voir docstring).
from .models_plans import (  # noqa: E402,F401
    Capability, Entitlement, EntitlementHistory, EntitlementsSettings, HolderLock, Product, ProductPrice,
    ProductVersion, ProductVersionCapability, Purchase,
)
from .models_promotions import (  # noqa: E402,F401
    Promotion, PromotionCreditUse, PromotionPackage, PromotionPackagePrice, PromotionsSettings,
)

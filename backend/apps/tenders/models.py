"""Appels d'offres et soumissions scellées (CDC §3.13).

Références vers les autres domaines par UUID ; documents des soumissions dans le stockage PRIVÉ. Le scellement est
garanti par `services.py` : aucune soumission n'est servie à l'émetteur avant `closes_at`, et le modèle des
soumissions n'est volontairement pas enregistré dans l'administration.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.common.models import BaseModel, SingletonSettingsModel
from apps.common.private_files import PrivateDocumentStorage, bid_upload_to

from .files import delete_after_commit


class TenderSettings(SingletonSettingsModel):
    """Limites des appels d'offres, modifiables dans le back-office (règle 11). Ligne unique."""

    document_max_mb = models.PositiveIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Taille maximale du document d'une soumission (Mo).",
    )
    note_max_length = models.PositiveIntegerField(
        default=2000, validators=[MinValueValidator(100), MaxValueValidator(10000)],
    )
    description_max_length = models.PositiveIntegerField(
        default=8000, validators=[MinValueValidator(500), MaxValueValidator(20000)],
    )
    min_open_minutes = models.PositiveIntegerField(
        default=60, validators=[MinValueValidator(1), MaxValueValidator(43200)],
        help_text="Délai minimal entre la publication et la date limite (minutes).",
    )

    class Meta:
        verbose_name = "réglages des appels d'offres"
        verbose_name_plural = "réglages des appels d'offres"

    def __str__(self):
        return "Réglages des appels d'offres"


class Tender(BaseModel):
    STATUS_PUBLISHED = 'PUBLISHED'
    STATUS_AWARDED = 'AWARDED'
    STATUS_CANCELLED = 'CANCELLED'
    # « Clôturé » n'est pas stocké : il se déduit de `closes_at` (aucune dépendance à une tâche planifiée).
    STATUS_CLOSED = 'CLOSED'
    STATUS_CHOICES = ((STATUS_PUBLISHED, "Publié"), (STATUS_AWARDED, "Attribué"), (STATUS_CANCELLED, "Annulé"))
    MODE_ONLINE = 'ONLINE'
    MODE_OFFLINE = 'OFFLINE'
    MODE_CHOICES = ((MODE_ONLINE, "Dépôt en ligne"), (MODE_OFFLINE, "Hors plateforme"))

    organization_id = models.UUIDField(db_index=True)
    created_by_id = models.UUIDField(null=True, blank=True)
    reference = models.CharField(max_length=50)
    title = models.CharField(max_length=150)
    category_id = models.UUIDField(null=True, blank=True)
    city_id = models.UUIDField(null=True, blank=True)
    description = models.TextField()
    conditions = models.TextField(blank=True, default='')
    submission_mode = models.CharField(max_length=10, choices=MODE_CHOICES, default=MODE_ONLINE)
    offline_instructions = models.CharField(max_length=500, blank=True, default='')
    closes_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PUBLISHED)
    opened_at = models.DateTimeField(null=True, blank=True)
    awarded_submission_id = models.UUIDField(null=True, blank=True)
    publish_winner = models.BooleanField(default=False)

    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne (apps.common.locking)

    class Meta:
        verbose_name = "appel d'offres"
        verbose_name_plural = "appels d'offres"
        ordering = ['-created_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['organization_id', 'reference'], name='tender_unique_reference'),
        ]
        indexes = [models.Index(fields=['status', 'closes_at'], name='tender_status_closing')]

    def __str__(self):
        return f"{self.reference} {self.title}"


class TenderSubmission(BaseModel):
    CURRENCY_CHOICES = (('USD', "Dollar américain"), ('CDF', "Franc congolais"))  # devises acceptées (formulaire)
    BIDDER_CHOICES = ((CONTEXT_ORGANIZATION, "Organisation"), (CONTEXT_PROVIDER, "Prestataire individuel"))

    tender = models.ForeignKey(Tender, on_delete=models.PROTECT, related_name='submissions')
    bidder_context_type = models.CharField(max_length=20, choices=BIDDER_CHOICES)
    bidder_context_id = models.UUIDField()
    submitted_by_id = models.UUIDField(null=True, blank=True)
    receipt_reference = models.CharField(max_length=20, unique=True)
    # Contenu scellé (ADR 0013) : montant, devise et note vivent dans `payload_enc` (AES-256-GCM, base64) ; la clé de
    # données enveloppée est dans `wrapped_dek`, sous la clé maître `key_version`. Lecture : `services.read_submission_content`.
    payload_enc = models.TextField(blank=True, default='')
    wrapped_dek = models.CharField(max_length=200, blank=True, default='')
    key_version = models.CharField(max_length=20, blank=True, default='', db_index=True)
    document = models.FileField(upload_to=bid_upload_to, storage=PrivateDocumentStorage(), max_length=100)
    document_sha256 = models.CharField(max_length=64)
    submitted_at = models.DateTimeField()

    class Meta:
        verbose_name = "soumission"
        ordering = ['submitted_at', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['tender', 'bidder_context_type', 'bidder_context_id'], name='tender_unique_bidder',
            ),
        ]
        indexes = [models.Index(fields=['bidder_context_type', 'bidder_context_id'], name='tender_bidder')]

    def __str__(self):
        return self.receipt_reference  # jamais de montant ni de soumissionnaire


@receiver(post_delete, sender=TenderSubmission)
def _delete_document_file(sender, instance, **kwargs):
    delete_after_commit(instance.document.storage, instance.document.name)  # robuste : n'annule pas un retrait validé

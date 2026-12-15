"""Diffusion automatique sur la page Facebook d'une organisation (L2-10).

Le jeton d'accès est stocké chiffré (`crypto.py`) et n'est jamais renvoyé par l'API. Références inter-domaines par UUID."""
import uuid

from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

CONTENT_EVENT, CONTENT_CAMPAIGN, CONTENT_JOB = 'EVENT', 'CAMPAIGN', 'JOB'
CONTENT_CHOICES = ((CONTENT_EVENT, "Événement"), (CONTENT_CAMPAIGN, "Campagne"), (CONTENT_JOB, "Offre d'emploi"))


class SocialSettings(SingletonSettingsModel):
    """Réglages administrables (règle 11) : plafond de tentatives, délai entre deux essais, taille de lot."""

    max_attempts = models.PositiveSmallIntegerField("tentatives maximales", default=5)
    retry_delay_minutes = models.PositiveSmallIntegerField("délai entre deux tentatives (minutes)", default=15)
    batch_size = models.PositiveSmallIntegerField("publications traitées par passage", default=50)
    sending_timeout_minutes = models.PositiveSmallIntegerField(
        "délai avant reprise d'un envoi interrompu (minutes)", default=10)

    class Meta:
        verbose_name = "réglages de diffusion sociale"
        verbose_name_plural = "réglages de diffusion sociale"


class SocialConnection(BaseModel):
    ACTIVE, DISCONNECTED = 'ACTIVE', 'DISCONNECTED'
    STATUS_CHOICES = ((ACTIVE, "Connectée"), (DISCONNECTED, "Déconnectée"))

    organization_id = models.UUIDField(unique=True)
    provider = models.CharField(max_length=20, default='facebook')
    page_id = models.CharField(max_length=64)
    page_name = models.CharField(max_length=150)
    token_encrypted = models.TextField(blank=True, default='')  # jamais exposé
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=ACTIVE)
    publish_events = models.BooleanField(default=True)
    publish_campaigns = models.BooleanField(default=True)
    publish_jobs = models.BooleanField(default=True)
    connected_by_id = models.UUIDField(null=True, blank=True)
    connected_at = models.DateTimeField(null=True, blank=True)
    disconnected_at = models.DateTimeField(null=True, blank=True)

    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne (apps.common.locking)

    class Meta:
        verbose_name = "connexion sociale"
        verbose_name_plural = "connexions sociales"

    def __str__(self):
        return f'{self.page_name} ({self.status})'

    def wants(self, content_type) -> bool:
        return {CONTENT_EVENT: self.publish_events, CONTENT_CAMPAIGN: self.publish_campaigns,
                CONTENT_JOB: self.publish_jobs}.get(content_type, False)


class SocialPost(BaseModel):
    PENDING, SENDING, SENT, FAILED = 'PENDING', 'SENDING', 'SENT', 'FAILED'
    STATUS_CHOICES = ((PENDING, "En attente"), (SENDING, "Envoi en cours"), (SENT, "Publiée"), (FAILED, "Échec"))

    connection = models.ForeignKey(SocialConnection, on_delete=models.CASCADE, related_name='posts')
    organization_id = models.UUIDField(db_index=True)
    content_type = models.CharField(max_length=20, choices=CONTENT_CHOICES)
    content_id = models.UUIDField()
    sponsored = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True, default='')
    external_id = models.CharField(max_length=100, blank=True, default='')
    message = models.TextField(blank=True, default='')  # texte réellement publié (renseigné à l'envoi)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # Prise en charge avant l'appel réseau : jeton de l'exécution qui envoie et heure (reprise des envois périmés).
    claim_token = models.CharField(max_length=36, blank=True, default='')
    claimed_at = models.DateTimeField(null=True, blank=True)

    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne (apps.common.locking)

    class Meta:
        verbose_name = "publication sociale"
        verbose_name_plural = "publications sociales"
        ordering = ['-created_at', 'id']
        unique_together = [('connection', 'content_type', 'content_id')]

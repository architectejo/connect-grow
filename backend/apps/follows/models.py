"""Suivi (abonnés) et fil de publications des pages publiques (DEMO-A, L1-03 et L1-07).

Les références vers les autres domaines sont des UUID, sans clé étrangère (CDC §5.4) : le compte abonné
(`user_id`), le contexte suivi (`context_type`, `context_id`) et l'auteur d'une publication.
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.common.image_uploads import delete_image_after_commit
from apps.common.images import sanitize_uploaded_field, validate_image_pixels, validate_image_upload_size
from apps.common.models import BaseModel, SingletonSettingsModel

FOLLOWABLE_CHOICES = (
    (CONTEXT_ORGANIZATION, "Organisation"),
    (CONTEXT_PROVIDER, "Prestataire individuel"),
)


class FollowSettings(SingletonSettingsModel):
    """Limites du suivi et du fil, modifiables dans le back-office (règle 11). Ligne unique."""

    post_max_length = models.PositiveIntegerField(
        default=1000, validators=[MinValueValidator(10), MaxValueValidator(5000)],
        help_text="Longueur maximale du texte d'une publication (caractères).",
    )
    max_posts_per_day = models.PositiveIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(200)],
        help_text="Publications maximum par organisation sur 24 heures glissantes.",
    )
    notification_window_hours = models.PositiveIntegerField(
        default=24, validators=[MinValueValidator(1), MaxValueValidator(720)],
        help_text="Un abonné reçoit au plus une notification « nouvelle publication » par organisation et par "
                  "fenêtre de cette durée (anti-spam).",
    )
    max_follows_per_account = models.PositiveIntegerField(
        default=500, validators=[MinValueValidator(1), MaxValueValidator(10000)],
        help_text="Nombre maximal d'abonnements par compte.",
    )

    class Meta:
        app_label = 'follows'
        verbose_name = "réglages du suivi et des publications"
        verbose_name_plural = "réglages du suivi et des publications"

    def __str__(self):
        return "Réglages du suivi et des publications"


class Follow(BaseModel):
    """Abonnement d'un compte à une organisation ou à un prestataire. Unique par (compte, cible)."""

    user_id = models.UUIDField(db_index=True)
    context_type = models.CharField(max_length=20, choices=FOLLOWABLE_CHOICES)
    context_id = models.UUIDField()
    notify_posts = models.BooleanField(default=True)
    # Dernière notification « nouvelle publication » envoyée pour cet abonnement (anti-spam).
    last_notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'follows'
        constraints = [
            models.UniqueConstraint(fields=['user_id', 'context_type', 'context_id'], name='follow_unique_target'),
        ]
        indexes = [models.Index(fields=['context_type', 'context_id'], name='follow_target')]

    def __str__(self):
        return f"{self.user_id} -> {self.context_type}:{self.context_id}"


class Post(BaseModel):
    """Publication du fil d'une organisation. Aucun auteur n'est exposé publiquement."""

    context_type = models.CharField(max_length=20, choices=FOLLOWABLE_CHOICES, default=CONTEXT_ORGANIZATION)
    context_id = models.UUIDField()
    author_id = models.UUIDField(null=True, blank=True)
    body = models.TextField()
    image = models.ImageField(
        upload_to='org_posts/', null=True, blank=True,
        validators=[validate_image_upload_size, validate_image_pixels],
    )

    class Meta:
        app_label = 'follows'
        ordering = ['-created_at', 'id']
        indexes = [models.Index(fields=['context_type', 'context_id', 'created_at'], name='post_context_date')]

    def save(self, *args, **kwargs):
        self.image = sanitize_uploaded_field(self.image)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Publication {self.pk}"


@receiver(post_delete, sender=Post, dispatch_uid='follows.delete_post_image')
def delete_post_image(sender, instance, **kwargs):
    """La suppression d'une publication est définitive (ni corbeille ni copie de preuve) : le fichier part avec elle."""
    delete_image_after_commit(instance.image, f"la publication {instance.pk}")

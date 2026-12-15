from django.conf import settings
from django.db import models

from apps.common.contexts import ALL_CONTEXT_CHOICES
from apps.common.models import BaseModel


class Notification(BaseModel):
    """Notification interne adressée à un utilisateur (CDC 3.6). Créée par les autres
    domaines via `apps.notifications.services.notify`."""

    class NotificationType(models.TextChoices):
        COMMENT = 'COMMENT', "Nouveau commentaire"
        CONTACT = 'CONTACT', "Demande de contact"
        EXCHANGE = 'EXCHANGE', "Proposition d'échange"
        MESSAGE = 'MESSAGE', "Nouveau message"
        EXPIRATION = 'EXPIRATION', "Annonce bientôt expirée"
        SYSTEM = 'SYSTEM', "Système"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    notification_type = models.CharField(max_length=20, choices=NotificationType.choices)
    title = models.CharField(max_length=255)
    content = models.TextField()
    link = models.CharField(max_length=255, null=True, blank=True)
    is_read = models.BooleanField(default=False)
    # Contexte auquel la notification se rattache (ADR 0006, 4.5) : nul = contexte personnel (norme unique : aucun remplissage). Schéma seulement en
    # T5b : aucun code ne les lit ni ne les écrit avant T6.
    context_type = models.CharField(max_length=20, choices=ALL_CONTEXT_CHOICES, null=True, blank=True)
    context_id = models.UUIDField(null=True, blank=True)
    # Web Push différé : vrai tant que la commande `send_push` n'a pas pris la notification en charge (hors requête).
    push_pending = models.BooleanField(default=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['push_pending', 'created_at'], name='notif_push_pending'),
            models.Index(fields=['user', 'is_read'], name='notif_user_read'),
            models.Index(fields=['user', 'context_type', 'context_id'], name='notif_user_ctx'),
        ]

    def __str__(self):
        return f"Notification pour {self.user_id} : {self.title}"


class NotificationPreference(BaseModel):
    """Canaux activés par type de notification (CDC 3.15). Absence de ligne = valeurs par défaut (tout activé) :
    on n'écrit une ligne que lorsque l'utilisateur change un réglage."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notification_preferences')
    notification_type = models.CharField(max_length=20, choices=Notification.NotificationType.choices)
    push_enabled = models.BooleanField(default=True)
    email_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'notification_type'], name='notif_pref_unique')]


class DigestSetting(BaseModel):
    """Réglage global du résumé quotidien par e-mail ; absence de ligne = activé."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='digest_setting')
    digest_enabled = models.BooleanField(default=True)


class PushSubscription(BaseModel):
    """Abonnement Web Push d'un navigateur (un utilisateur peut en avoir plusieurs). Les clés `p256dh` et `auth`
    sont des secrets de chiffrement du navigateur : jamais renvoyées par l'API."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='push_subscriptions')
    endpoint = models.CharField(max_length=500, unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=255, blank=True, default='')
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user'], name='push_sub_user')]


class DigestLog(BaseModel):
    """Un résumé par utilisateur et par jour : garantit l'idempotence de `send_daily_digest`."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='digest_logs')
    day = models.DateField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'day'], name='digest_log_unique')]

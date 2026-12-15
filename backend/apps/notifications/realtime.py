"""Diffusion temps réel des notifications : après enregistrement (`on_commit`), ne crée aucune donnée."""
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.common.realtime import publish

from .models import Notification
from .signals import notifications_changed

GROUP_PREFIX = 'notifications'


def _broadcast(user_id, payload):
    transaction.on_commit(lambda: publish(GROUP_PREFIX, [user_id], payload), robust=True)


@receiver(post_save, sender=Notification, dispatch_uid='notifications.realtime.saved')
def notification_saved(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    if created:
        _broadcast(instance.user_id, {'type': 'notification.created', 'notification': str(instance.pk)})
    else:
        _broadcast(instance.user_id, {'type': 'notifications.changed'})


@receiver(notifications_changed, dispatch_uid='notifications.realtime.changed')
def notifications_updated(sender, user_id, **kwargs):
    _broadcast(user_id, {'type': 'notifications.changed'})


# Le Web Push n'est plus envoyé ici : il attendait le réseau (pywebpush) dans la requête du publieur. La notification
# naît avec `push_pending=True` ; la commande `send_push` (cron, lot borné) l'envoie hors requête.

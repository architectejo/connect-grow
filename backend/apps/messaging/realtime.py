"""Diffusion temps réel de la messagerie : déclenchée APRÈS l'enregistrement (`on_commit`), ne crée aucune donnée."""
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.common.realtime import publish

from . import services
from .models import Message
from .signals import conversation_read

GROUP_PREFIX = 'messaging'


def _broadcast(conversation, payload):
    transaction.on_commit(
        lambda: publish(GROUP_PREFIX, services.get_recipient_ids(conversation), payload), robust=True,
    )


@receiver(post_save, sender=Message, dispatch_uid='messaging.realtime.message_created')
def message_created(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        _broadcast(instance.conversation, {
            'type': 'message.created', 'conversation': str(instance.conversation_id), 'message': str(instance.pk),
        })


@receiver(conversation_read, dispatch_uid='messaging.realtime.conversation_read')
def conversation_was_read(sender, conversation, **kwargs):
    _broadcast(conversation, {'type': 'conversation.read', 'conversation': str(conversation.pk)})

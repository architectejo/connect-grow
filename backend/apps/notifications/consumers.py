from channels.db import database_sync_to_async

from apps.common.realtime import AuthenticatedPushConsumer
from apps.common.utils import parse_uuid

from . import services
from .realtime import GROUP_PREFIX


class NotificationConsumer(AuthenticatedPushConsumer):
    """`/ws/notifications/` : nouvelles notifications et changements d'état de lecture du compte."""

    group_prefix = GROUP_PREFIX

    async def is_allowed(self, payload) -> bool:
        if payload.get('type') != 'notification.created':
            return True
        # Même règle de visibilité que la liste HTTP (membre retiré, compte sanctionné).
        notification_id = parse_uuid(payload.get('notification'))
        if notification_id is None:
            return False
        return await database_sync_to_async(
            lambda: services.visible_notifications(self.user.pk).filter(pk=notification_id).exists()
        )()

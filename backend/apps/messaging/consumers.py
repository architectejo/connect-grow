from channels.db import database_sync_to_async

from apps.common.realtime import AuthenticatedPushConsumer
from apps.common.utils import parse_uuid

from . import services
from .realtime import GROUP_PREFIX


class MessagingConsumer(AuthenticatedPushConsumer):
    """`/ws/messaging/` : nouveaux messages et lectures des conversations accessibles au compte."""

    group_prefix = GROUP_PREFIX

    async def is_allowed(self, payload) -> bool:
        # Accès revérifié en base à la livraison : un membre retiré ne reçoit plus rien.
        conversation_id = parse_uuid(payload.get('conversation'))
        if conversation_id is None:
            return False
        return await database_sync_to_async(services.has_access)(self.user, conversation_id)

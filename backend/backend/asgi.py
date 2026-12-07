"""
Point d'entrée ASGI : HTTP (Django) et WebSocket (Channels), servis par Daphne.

Les routes WebSocket vivent sous `/ws/<module>/`, dans `messaging` et `notifications` (extraction future possible).
L'authentification se fait par la première trame (voir `apps.common.realtime`), jamais par l'URL.
"""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings')

django_application = get_asgi_application()  # charge les applications avant d'importer les consumers

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import OriginValidator  # noqa: E402
from django.conf import settings  # noqa: E402

from apps.messaging.routing import websocket_urlpatterns as messaging_routes  # noqa: E402
from apps.notifications.routing import websocket_urlpatterns as notification_routes  # noqa: E402

application = ProtocolTypeRouter({
    'http': django_application,
    'websocket': OriginValidator(
        URLRouter(messaging_routes + notification_routes),
        ['*'] if settings.DEBUG else settings.CORS_ALLOWED_ORIGINS,
    ),
})

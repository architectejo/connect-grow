from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.notifications'
    label = 'notifications'

    def ready(self):
        from . import events  # noqa: F401  (enregistre les abonnés aux événements)
        from . import realtime  # noqa: F401  (diffusion temps réel après enregistrement)

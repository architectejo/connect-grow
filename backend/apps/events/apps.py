from django.apps import AppConfig


class EventsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.events'
    label = 'events'

    def ready(self):
        from . import subscribers  # noqa: F401  (enregistre les abonnés aux événements de domaine)

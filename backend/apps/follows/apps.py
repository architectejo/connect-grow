from django.apps import AppConfig


class FollowsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.follows'
    label = 'follows'

    def ready(self):
        from . import events  # noqa: F401  (enregistre les abonnés aux événements)

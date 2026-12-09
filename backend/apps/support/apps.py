from django.apps import AppConfig


class SupportConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.support'
    label = 'support'
    verbose_name = "Aide et support"

    def ready(self):
        from . import subscribers  # noqa: F401  (abonné aux événements de domaine)

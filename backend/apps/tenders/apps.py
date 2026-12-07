from django.apps import AppConfig


class TendersConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.tenders'
    label = 'tenders'
    verbose_name = "Appels d'offres"

    def ready(self):
        from . import events  # noqa: F401  (enregistre les abonnés aux événements)

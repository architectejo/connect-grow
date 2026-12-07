from django.apps import AppConfig


class JobsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.jobs'
    label = 'jobs'
    verbose_name = "Offres d'emploi"

    def ready(self):
        from . import events  # noqa: F401  (enregistre les abonnés aux événements)

from django.apps import AppConfig


class CampaignsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.campaigns'
    label = 'campaigns'
    verbose_name = "Campagnes ONG et dons"

    def ready(self):
        from . import subscribers  # noqa: F401  (enregistre les abonnés aux événements de domaine)

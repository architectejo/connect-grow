from django.apps import AppConfig


class SocialConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.social'
    label = 'social'
    verbose_name = "Diffusion sociale"

    def ready(self):
        from . import subscribers  # noqa: F401  (enregistre les abonnés aux événements de domaine)

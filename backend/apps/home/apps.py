from django.apps import AppConfig


class HomeConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.home'
    label = 'home'
    verbose_name = "Accueil public"

    def ready(self):
        from . import events  # noqa: F401  (abonnés d'invalidation du cache de l'accueil)

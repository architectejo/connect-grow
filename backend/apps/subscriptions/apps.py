from django.apps import AppConfig


class SubscriptionsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.subscriptions'
    label = 'subscriptions'
    verbose_name = "Abonnements aux services"

    def ready(self):
        from . import subscribers  # noqa: F401  (enregistre les abonnés aux événements de domaine)

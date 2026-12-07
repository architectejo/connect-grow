from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.payments'
    label = 'payments'

    def ready(self):
        from . import checks  # noqa: F401  (contrôle du faux fournisseur)
        from . import events  # noqa: F401  (enregistre les abonnés aux événements)

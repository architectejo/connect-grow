"""Contrôle de démarrage : la clé de signature des QR de billets est obligatoire hors développement et test."""
from django.conf import settings
from django.core.checks import Error, register

from . import tokens


@register()
def check_ticket_secret(app_configs, **kwargs):
    if getattr(settings, 'DJANGO_ENV', 'production') in ('dev', 'test'):
        return []
    secret = tokens._secret()
    if not secret or secret == settings.SECRET_KEY:
        return [Error(
            "EVENTS_TICKET_SECRET est absent (ou identique à SECRET_KEY) : les QR des billets ne seraient pas signés "
            "par une clé dédiée.",
            hint="Définir EVENTS_TICKET_SECRET (valeur aléatoire distincte de SECRET_KEY) dans l'environnement.",
            id='events.E001',
        )]
    return []

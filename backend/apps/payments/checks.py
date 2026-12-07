"""Contrôle Django `payments.E001` : le faux fournisseur ne démarre jamais en production (ADR 0009, D13)."""
from django.core.checks import Error, register

from . import conf


@register()
def check_fake_provider(app_configs, **kwargs):
    errors = []
    if conf.provider_name() == 'fake' and conf.environment() == 'production':
        errors.append(Error(
            "Le faux fournisseur de paiement est configuré en production.",
            hint="Définir PAYMENTS_PROVIDER avec un fournisseur réel, ou DJANGO_ENV=dev hors production.",
            id='payments.E001',
        ))
    if conf.provider_name() == 'fake' and not conf.fake_provider_allowed() and conf.environment() != 'production':
        errors.append(Error(
            "Le faux fournisseur exige PAYMENTS_ALLOW_FAKE_PROVIDER=True.",
            hint="Aucun repli silencieux : sans autorisation explicite, les paiements sont indisponibles.",
            id='payments.E001',
        ))
    return errors

"""Registre des fournisseurs : choisi par configuration (PAYMENTS_PROVIDER), jamais par un `if` chez le
consommateur. Aucun repli silencieux (ADR 0009, D13)."""
from .. import conf
from .base import PaymentProvider

_FACTORIES = {}


def register(name, factory):
    _FACTORIES[name] = factory


def get_active_provider():
    """Le fournisseur configuré et autorisé, ou None (paiements indisponibles)."""
    name = conf.provider_name()
    if not name or name not in _FACTORIES:
        return None
    if name == 'fake' and not (conf.fake_provider_allowed() and conf.fake_webhook_secret()):
        return None
    return _FACTORIES[name]()


def _fake():
    from .fake import FakeProvider
    return FakeProvider()


register('fake', _fake)

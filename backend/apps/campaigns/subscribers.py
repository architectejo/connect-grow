"""Abonnés du domaine `campaigns` (ADR 0003) : paiements et remboursements des dons.

(Module nommé `subscribers` pour éviter `apps.campaigns.events`.)
"""
from apps.platform_core.registry import subscribe

from . import services


@subscribe('payments.payment_succeeded', name='campaigns.confirm_donation_on_payment')
def confirm_donation_on_payment(event):
    services.on_payment_succeeded(event.payload)


@subscribe('payments.payment_closed', name='campaigns.cancel_donation_on_payment_end')
def cancel_donation_on_payment_end(event):
    services.on_payment_closed(event.payload)


@subscribe('payments.refund_changed', name='campaigns.mark_donation_refunded')
def mark_donation_refunded(event):
    services.on_refund_changed(event.payload)

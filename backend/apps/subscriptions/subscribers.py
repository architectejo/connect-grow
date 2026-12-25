"""Abonnés du domaine `subscriptions` (ADR 0003) : paiements, remboursements et rappels de renouvellement.

(Module nommé `subscribers` pour éviter `apps.subscriptions.events`.)
"""
from apps.identity import services as identity_services
from apps.notifications import services as notifications_services
from apps.platform_core.registry import subscribe

from . import services


@subscribe('payments.payment_succeeded', name='subscriptions.activate_on_payment')
def activate_on_payment(event):
    services.on_payment_succeeded(event.payload)


@subscribe('payments.payment_closed', name='subscriptions.cancel_period_on_payment_end')
def cancel_period_on_payment_end(event):
    services.on_payment_closed(event.payload)


@subscribe('payments.refund_changed', name='subscriptions.reevaluate_on_refund')
def reevaluate_on_refund(event):
    services.on_refund_changed(event.payload)


@subscribe('subscriptions.renewal_reminder_due', name='subscriptions.notify_renewal_reminder')
def notify_renewal_reminder(event):
    """Rappel de renouvellement : une notification personnelle, jamais un prélèvement (texte sans donnée personnelle).
    Abonné au compte supprimé : personne à prévenir, l'événement est traité sans erreur."""
    info = services.reminder_info(event.payload)
    if info is None:
        return
    subscriber_id, plan_name, days_left, subscription_id = info
    if not identity_services.get_existing_account_ids([subscriber_id]):
        return
    when = "demain" if days_left <= 1 else f"dans {days_left} jours"
    notifications_services.notify(
        user_id=subscriber_id, notification_type=notifications_services.SYSTEM,
        title="Votre abonnement arrive à échéance",
        content=f"Votre abonnement « {plan_name} » arrive à échéance {when}. Rien n'est prélevé automatiquement : "
                "renouvelez-le depuis « Mes abonnements » pour le conserver.",
        link=f'/subscriptions/{subscription_id}',
    )

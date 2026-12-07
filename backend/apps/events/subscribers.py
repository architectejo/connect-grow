"""Abonnés du domaine `events` (ADR 0003) : paiements des billets et avis aux détenteurs.

(Module nommé `subscribers` pour éviter `apps.events.events`.)
"""
from django.utils import timezone

from apps.common.utils import parse_uuid
from apps.notifications import services as notifications_services
from apps.platform_core.registry import subscribe

from . import services
from .models import Event


@subscribe('payments.payment_succeeded', name='events.issue_tickets_on_payment')
def issue_tickets_on_payment(event):
    services.on_payment_succeeded(event.payload)


@subscribe('payments.payment_closed', name='events.release_seats_on_payment_end')
def release_seats_on_payment_end(event):
    services.on_payment_closed(event.payload)


@subscribe('payments.refund_changed', name='events.invalidate_tickets_on_refund')
def invalidate_tickets_on_refund(event):
    services.on_refund_changed(event.payload)


def _notify_holders(domain_event, title, template):
    """Notification personnelle à chaque détenteur (texte sans donnée personnelle)."""
    event = Event.objects.filter(pk=parse_uuid(domain_event.payload.get('event_id'))).first()
    if event is None:
        return
    content = template.format(title=event.title, date=f'{timezone.localtime(event.starts_at):%d/%m/%Y à %H:%M}')
    for holder_id in services.holder_ids(event.pk):
        notifications_services.notify(
            user_id=holder_id, notification_type=notifications_services.SYSTEM, title=title, content=content,
            link=f'/events/{event.pk}',
        )


@subscribe('events.event_cancelled', name='events.notify_holders_of_cancellation')
def notify_holders_of_cancellation(event):
    _notify_holders(event, "Événement annulé",
                    "L'événement « {title} » est annulé. Votre billet n'est plus valable. Pour un billet payé, une "
                    "demande de remboursement a été ouverte ; elle doit encore être traitée.")


@subscribe('events.event_postponed', name='events.notify_holders_of_postponement')
def notify_holders_of_postponement(event):
    _notify_holders(event, "Événement reporté",
                    "L'événement « {title} » est reporté au {date}. Votre billet reste valable.")

"""Abonnés du domaine `events` (ADR 0003) : paiements des billets et avis aux détenteurs.

(Module nommé `subscribers` pour éviter `apps.events.events`.)
"""
from django.utils import timezone

from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.notifications import services as notifications_services
from apps.platform_core.registry import subscribe

from . import services
from .models import Event

HOLDER_BATCH = 500  # comptes vérifiés par requête (le nombre de paramètres SQL est limité)


@subscribe('payments.payment_succeeded', name='events.issue_tickets_on_payment')
def issue_tickets_on_payment(event):
    services.on_payment_succeeded(event.payload)


@subscribe('payments.payment_closed', name='events.release_seats_on_payment_end')
def release_seats_on_payment_end(event):
    services.on_payment_closed(event.payload)


@subscribe('payments.refund_changed', name='events.invalidate_tickets_on_refund')
def invalidate_tickets_on_refund(event):
    services.on_refund_changed(event.payload)


def _notify_holders(domain_event, title, holders_of, templates):
    """Notification personnelle à chaque détenteur (texte sans donnée personnelle).

    `holders_of` rend `{détenteur: booléen}` et `templates` le texte de chaque cas : un avis n'annonce que ce qui est
    vrai pour son destinataire.

    Un détenteur au compte supprimé est ignoré : `Notification.user` est une clé étrangère et la livraison est une
    seule transaction, un seul compte absent priverait tous les autres de l'avis."""
    event = Event.objects.filter(pk=parse_uuid(domain_event.payload.get('event_id'))).first()
    if event is None:
        return
    date = f'{timezone.localtime(event.starts_at):%d/%m/%Y à %H:%M}'
    contents = {case: template.format(title=event.title, date=date) for case, template in templates.items()}
    holders = holders_of(event.pk)
    holder_ids = list(holders)
    for start in range(0, len(holder_ids), HOLDER_BATCH):
        for holder_id in identity_services.get_full_names(holder_ids[start:start + HOLDER_BATCH]):  # comptes existants
            notifications_services.notify(
                user_id=holder_id, notification_type=notifications_services.SYSTEM, title=title,
                content=contents[holders[holder_id]], link=f'/events/{event.pk}',
            )


@subscribe('events.event_cancelled', name='events.notify_holders_of_cancellation')
def notify_holders_of_cancellation(event):
    text = "L'événement « {title} » est annulé. Votre billet n'est plus valable."
    _notify_holders(event, "Événement annulé", services.holders_after_cancellation, {
        True: text + " Une demande de remboursement a été ouverte pour la somme payée et pas encore remboursée ; elle "
                     "doit encore être traitée.",
        False: text,
    })


@subscribe('events.event_postponed', name='events.notify_holders_of_postponement')
def notify_holders_of_postponement(event):
    text = "L'événement « {title} » est reporté au {date}."
    _notify_holders(event, "Événement reporté", services.holders_after_postponement, {
        True: text + " Votre billet reste valable.",
        False: text + " Votre billet a déjà été scanné à l'entrée.",
    })

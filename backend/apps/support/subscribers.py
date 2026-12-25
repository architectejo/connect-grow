"""Abonné de `support` : prévient le demandeur d'une réponse ou d'un changement de statut (ADR 0003)."""
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.notifications import services as notifications_services
from apps.platform_core.registry import PermanentEventError, subscribe

STATUS_LABELS = {'OPEN': "ouverte", 'IN_PROGRESS': "en cours de traitement", 'RESOLVED': "résolue", 'CLOSED': "fermée"}


@subscribe('support.ticket_updated', name='support.notify_requester')
def notify_requester(event):
    payload = event.payload or {}
    user_id, ticket_id = parse_uuid(payload.get('user_id')), parse_uuid(payload.get('ticket_id'))
    if user_id is None or ticket_id is None:
        raise PermanentEventError("charge utile invalide")
    if not identity_services.get_existing_account_ids([user_id]):
        return  # compte supprimé : personne à prévenir, la réponse reste dans la demande
    if payload.get('change') == 'reply':
        title, content = "Réponse du support", "Le support a répondu à votre demande."
    else:
        title = "Votre demande a changé de statut"
        content = f"Votre demande est maintenant {STATUS_LABELS.get(payload.get('status'), 'mise à jour')}."
    notifications_services.notify(
        user_id=user_id, notification_type='SYSTEM', title=title, content=content, link=f'/aide/demandes/{ticket_id}')

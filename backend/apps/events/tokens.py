"""Jeton du QR code d'un billet : `CPT1.<identifiant du billet>.<signature HMAC-SHA256>`.

Aucune donnée personnelle ; non devinable (UUID v4 aléatoire et signature de 192 bits liée au billet ET à
l'événement). Clé : `EVENTS_TICKET_SECRET` (environnement) si définie, sinon `SECRET_KEY`. Changer la clé invalide
les QR déjà affichés (ils sont recalculés à la lecture, donc l'application les réaffiche à jour).
"""
import base64
import hmac
import os
import uuid

from django.conf import settings
from django.utils.crypto import salted_hmac

PREFIX = 'CPT1'
SIGNATURE_LENGTH = 32  # caractères base64url
MAX_TOKEN_LENGTH = 120


def _secret():
    return getattr(settings, 'EVENTS_TICKET_SECRET', None) or os.environ.get('EVENTS_TICKET_SECRET') or None


def _signature(ticket_id: uuid.UUID, event_id: uuid.UUID) -> str:
    digest = salted_hmac(
        'apps.events.ticket-qr', f'{PREFIX}.{ticket_id.hex}.{event_id.hex}', secret=_secret(), algorithm='sha256',
    ).digest()
    return base64.urlsafe_b64encode(digest).decode()[:SIGNATURE_LENGTH]


def build_token(ticket_id: uuid.UUID, event_id: uuid.UUID) -> str:
    return f'{PREFIX}.{ticket_id.hex}.{_signature(ticket_id, event_id)}'


def read_token(token, event_id: uuid.UUID):
    """Identifiant du billet si la signature est valide POUR CET ÉVÉNEMENT, sinon None (temps constant)."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH:
        return None
    parts = token.strip().split('.')
    if len(parts) != 3 or parts[0] != PREFIX or len(parts[1]) != 32:
        return None
    try:
        ticket_id = uuid.UUID(hex=parts[1])
    except ValueError:
        return None
    if ticket_id.hex != parts[1]:
        return None
    if not hmac.compare_digest(_signature(ticket_id, event_id).encode(), parts[2].encode()):
        return None
    return ticket_id

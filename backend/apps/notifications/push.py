"""Web Push : interface de fournisseur, fournisseur « fake » (développement, tests) et fournisseur `pywebpush`
(chargé à la demande : la dépendance reste optionnelle). Le contenu d'un push est générique : aucune donnée personnelle."""
import json
import logging

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from .models import Notification, NotificationPreference, PushSubscription

logger = logging.getLogger(__name__)


class PushDeliveryError(Exception):
    def __init__(self, message, gone=False):
        super().__init__(message)
        self.gone = gone  # True : abonnement expiré (404/410), à supprimer


class PushProvider:
    def send(self, subscription, payload: dict) -> None:
        raise NotImplementedError


class FakePushProvider(PushProvider):
    """Ne contacte personne : journalise et garde les envois en mémoire (consultables dans les tests)."""

    sent = []

    def send(self, subscription, payload):
        self.sent.append({'endpoint': subscription.endpoint, 'payload': payload})
        logger.info("[push fake] vers %s : %s", subscription.endpoint[:40], json.dumps(payload, ensure_ascii=False))


class PywebpushProvider(PushProvider):
    def send(self, subscription, payload):
        try:
            from pywebpush import WebPushException, webpush
        except ImportError as exc:
            raise ImproperlyConfigured("pywebpush n'est pas installé : WEBPUSH_PROVIDER=pywebpush impossible.") from exc
        try:
            webpush(
                subscription_info={'endpoint': subscription.endpoint,
                                   'keys': {'p256dh': subscription.p256dh, 'auth': subscription.auth}},
                data=json.dumps(payload),
                vapid_private_key=settings.VAPID_PRIVATE_KEY,
                vapid_claims={'sub': settings.VAPID_CLAIMS_SUBJECT},
            )
        except WebPushException as exc:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
            raise PushDeliveryError(str(exc), gone=status in (404, 410)) from exc


def get_provider() -> PushProvider:
    name = getattr(settings, 'WEBPUSH_PROVIDER', 'fake')
    if name == 'pywebpush':
        return PywebpushProvider()
    return FakePushProvider()


def build_payload(notification) -> dict:
    """Charge utile générique : le titre est le libellé du type, jamais le titre ni le contenu de la notification."""
    label = Notification.NotificationType(notification.notification_type).label
    return {'title': label, 'body': "Ouvrez Connecte+ pour consulter votre notification.",
            'url': notification.link or '/notifications', 'tag': str(notification.id)}


def push_enabled_for(user_id, notification_type) -> bool:
    pref = NotificationPreference.objects.filter(user_id=user_id, notification_type=notification_type).first()
    return pref.push_enabled if pref else True


def send_for_notification(notification) -> int:
    """Pousse la notification vers les navigateurs abonnés de son destinataire ; renvoie le nombre d'envois réussis.
    Ne lève jamais : un push raté ne doit pas casser l'appelant."""
    if not push_enabled_for(notification.user_id, notification.notification_type):
        return 0
    provider = get_provider()
    payload = build_payload(notification)
    sent = 0
    for subscription in PushSubscription.objects.filter(user_id=notification.user_id):
        try:
            provider.send(subscription, payload)
        except PushDeliveryError as exc:
            if exc.gone:
                subscription.delete()
            else:
                logger.warning("Échec d'envoi push : %s", exc)
            continue
        except Exception:  # noqa: BLE001 - fournisseur externe : on journalise et on continue
            logger.exception("Échec d'envoi push")
            continue
        subscription.last_used_at = timezone.now()
        subscription.save(update_fields=['last_used_at'])
        sent += 1
    return sent

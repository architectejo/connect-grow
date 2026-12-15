"""Web Push : interface de fournisseur, fournisseur « fake » (développement, tests) et fournisseur `pywebpush`
(chargé à la demande : la dépendance reste optionnelle). Le contenu d'un push est générique : aucune donnée personnelle."""
import json
import logging

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from . import push_security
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


def _no_redirect_session():
    """Session `requests` qui ne suit jamais une redirection (un service push légitime n'en renvoie pas)."""
    import requests

    class NoRedirectSession(requests.Session):
        def request(self, method, url, **kwargs):
            kwargs['allow_redirects'] = False
            return super().request(method, url, **kwargs)

    return NoRedirectSession()


class PywebpushProvider(PushProvider):
    def send(self, subscription, payload):
        push_security.validate_endpoint(subscription.endpoint)
        push_security.assert_public_host(subscription.endpoint)  # DNS résolu avant tout envoi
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
                timeout=getattr(settings, 'WEBPUSH_TIMEOUT_SECONDS', 10),
                requests_session=_no_redirect_session(),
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
    Ne lève jamais : un push raté ne doit pas casser l'appelant. La visibilité est revérifiée au moment de l'envoi
    (membre révoqué, sanction) : une notification devenue invisible n'est pas poussée."""
    from . import services  # import tardif : services importe ce module indirectement

    if not push_enabled_for(notification.user_id, notification.notification_type):
        return 0
    if not services.visible_notifications(notification.user_id).filter(pk=notification.pk).exists():
        return 0
    provider = get_provider()
    payload = build_payload(notification)
    sent = 0
    for subscription in PushSubscription.objects.filter(user_id=notification.user_id):
        try:
            push_security.validate_endpoint(subscription.endpoint)  # lignes antérieures à la liste blanche
        except push_security.EndpointRefused:
            subscription.delete()
            continue
        try:
            provider.send(subscription, payload)
        except push_security.EndpointRefused as exc:
            logger.warning("Endpoint push refusé : %s", exc)
            continue
        except PushDeliveryError as exc:
            if exc.gone:  # 404/410 : appareil mort ou désabonné par le navigateur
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


def send_pending(limit=None, now=None) -> dict:
    """Envoie par lot les Web Push différés. Chaque notification est prise en charge par un `UPDATE` conditionnel
    (`push_pending` vrai -> faux) : deux exécutions concurrentes ne l'envoient pas deux fois. Les notifications plus
    vieilles que `WEBPUSH_MAX_AGE_MINUTES` sont abandonnées (un push tardif n'a plus de sens)."""
    from datetime import timedelta

    now = now or timezone.now()
    limit = limit or getattr(settings, 'WEBPUSH_BATCH_SIZE', 200)
    max_age = getattr(settings, 'WEBPUSH_MAX_AGE_MINUTES', 60)
    stale = Notification.objects.filter(push_pending=True, created_at__lt=now - timedelta(minutes=max_age))
    dropped = stale.update(push_pending=False)
    counts = {'notified': 0, 'pushed': 0, 'skipped': 0, 'dropped': dropped}
    ids = list(Notification.objects.filter(push_pending=True).order_by('created_at', 'id')
               .values_list('pk', flat=True)[:limit])
    for pk in ids:
        if not Notification.objects.filter(pk=pk, push_pending=True).update(push_pending=False):
            counts['skipped'] += 1
            continue
        notification = Notification.objects.filter(pk=pk).first()
        if notification is None:
            continue
        counts['notified'] += 1
        counts['pushed'] += send_for_notification(notification)
    return counts

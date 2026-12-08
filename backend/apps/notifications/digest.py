"""Résumé quotidien par e-mail des notifications non lues (CDC 3.15)."""
import logging
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError
from django.utils import timezone

from .models import DigestLog, DigestSetting, Notification, NotificationPreference
from .services import visible_notifications

logger = logging.getLogger(__name__)

UNSUBSCRIBE_SALT = 'notifications.digest.unsubscribe'
MAX_LISTED = 10


def make_unsubscribe_token(user_id) -> str:
    return signing.dumps({'u': str(user_id)}, salt=UNSUBSCRIBE_SALT)


def read_unsubscribe_token(token):
    """UUID (texte) de l'utilisateur, ou `None` si le jeton est invalide. Pas d'expiration : le lien doit
    fonctionner même dans un vieux courriel."""
    try:
        return signing.loads(token, salt=UNSUBSCRIBE_SALT)['u']
    except (signing.BadSignature, KeyError, TypeError):
        return None


def digest_enabled(user_id) -> bool:
    row = DigestSetting.objects.filter(user_id=user_id).first()
    return row.digest_enabled if row else True


def unsubscribe_url(user_id) -> str:
    base = getattr(settings, 'API_PUBLIC_URL', '').rstrip('/')
    return f"{base}/api/v1/interactions/digest/unsubscribe/?token={make_unsubscribe_token(user_id)}"


def _unread_for(user_id, since):
    muted = set(NotificationPreference.objects.filter(user_id=user_id, email_enabled=False)
                .values_list('notification_type', flat=True))
    return list(visible_notifications(user_id).filter(is_read=False, created_at__gte=since)
                .exclude(notification_type__in=muted).order_by('-created_at'))


def _render(user, items, url):
    lines = [f"- {n.title}" for n in items[:MAX_LISTED]]
    extra = len(items) - MAX_LISTED
    if extra > 0:
        lines.append(f"- … et {extra} autre(s)")
    count = len(items)
    subject = f"Connecte+ : {count} notification{'s' if count > 1 else ''} non lue{'s' if count > 1 else ''}"
    text = (
        f"Bonjour {user.full_name or ''},\n\n"
        f"Vous avez {count} notification{'s' if count > 1 else ''} non lue{'s' if count > 1 else ''} "
        f"des dernières 24 heures :\n\n" + "\n".join(lines) +
        "\n\nConnectez-vous à Connecte+ pour les consulter.\n\n"
        f"Ne plus recevoir ce résumé : {url}\n"
    )
    return subject, text


def send_daily_digest(now=None) -> dict:
    """Un e-mail par utilisateur ayant des notifications non lues sur 24 h. Idempotent : une ligne `DigestLog` par
    utilisateur et par jour est posée AVANT l'envoi (retirée si l'envoi échoue, pour un nouvel essai)."""
    from apps.identity import services as identity_services

    now = now or timezone.now()
    today = timezone.localdate(now)
    since = now - timedelta(hours=24)
    counts = {'sent': 0, 'skipped': 0, 'failed': 0}
    user_ids = Notification.objects.filter(is_read=False, created_at__gte=since).values_list('user_id', flat=True).distinct()
    for user_id in user_ids:
        user = identity_services.get_user_for_digest(user_id)
        if user is None or not user.email or not digest_enabled(user_id) or DigestLog.objects.filter(user_id=user_id, day=today).exists():
            counts['skipped'] += 1
            continue
        items = _unread_for(user_id, since)
        if not items:
            counts['skipped'] += 1
            continue
        try:
            log = DigestLog.objects.create(user_id=user_id, day=today)
        except IntegrityError:
            counts['skipped'] += 1
            continue
        url = unsubscribe_url(user_id)
        subject, text = _render(user, items, url)
        message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [user.email], headers={
            'List-Unsubscribe': f'<{url}>', 'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click'})
        try:
            message.send()
        except Exception:  # noqa: BLE001
            logger.exception("Échec d'envoi du résumé quotidien")
            log.delete()
            counts['failed'] += 1
            continue
        counts['sent'] += 1
    return counts

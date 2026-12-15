"""Diffusion sociale : connexion d'une page, file de publications, envoi avec reprise (L2-10).

Capacité requise : `org.edit_profile` (propriétaire et administrateurs) ; aucune capacité dédiée n'existe."""
import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.common.exception_handler import CodedAPIException
from apps.common.locking import LockTargetMissing, lock_row
from apps.identity import services as identity_services
from apps.moderation.services import record_audit

from . import content, crypto
from .models import (CONTENT_CAMPAIGN, CONTENT_EVENT, CONTENT_JOB, SocialConnection, SocialPost, SocialSettings)
from .providers import SocialDeliveryError, get_provider

CAP_MANAGE = 'org.edit_profile'
OPTION_FIELDS = ('publish_events', 'publish_campaigns', 'publish_jobs')


def get_settings() -> SocialSettings:
    return SocialSettings.get_solo()


def _authorize(user, organization_id):
    identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, CAP_MANAGE)


def _audit(user, action, connection, details=''):
    record_audit(user, action, target=connection, details=details, context=(CONTEXT_ORGANIZATION, connection.organization_id))


def get_connection(user, organization_id):
    """Connexion de l'organisation, ou None si jamais connectée."""
    _authorize(user, organization_id)
    return SocialConnection.objects.filter(organization_id=organization_id).first()


def connect(user, organization_id, *, page_id, page_name, token, options=None) -> SocialConnection:
    _authorize(user, organization_id)
    options = {k: v for k, v in (options or {}).items() if k in OPTION_FIELDS}
    with transaction.atomic():
        _lock_connection(organization_id)
        _authorize(user, organization_id)
        now = timezone.now()
        connection = SocialConnection.objects.filter(organization_id=organization_id).first()
        values = dict(page_id=page_id, page_name=page_name, token_encrypted=crypto.encrypt(token),
                      status=SocialConnection.ACTIVE, connected_by_id=user.pk, connected_at=now,
                      disconnected_at=None, **options)
        if connection is None:
            try:
                connection = SocialConnection.objects.create(organization_id=organization_id, **values)
            except IntegrityError:
                raise CodedAPIException("Connexion simultanée : réessayez.", 'social_conflict', 409)
        else:
            for name, value in values.items():
                setattr(connection, name, value)
            connection.save()
        _audit(user, 'SOCIAL_CONNECTED', connection, f'page_id={page_id}')
    return connection


def update_options(user, organization_id, options) -> SocialConnection:
    _authorize(user, organization_id)
    with transaction.atomic():
        _lock_connection(organization_id)
        connection = _active_connection(organization_id)
        changed = {k: v for k, v in options.items() if k in OPTION_FIELDS and getattr(connection, k) != v}
        if changed:
            for name, value in changed.items():
                setattr(connection, name, value)
            connection.save()
            _audit(user, 'SOCIAL_OPTIONS_CHANGED', connection, ','.join(f'{k}={v}' for k, v in sorted(changed.items())))
    return connection


def disconnect(user, organization_id) -> None:
    _authorize(user, organization_id)
    with transaction.atomic():
        _lock_connection(organization_id)
        connection = _active_connection(organization_id)
        connection.status, connection.token_encrypted = SocialConnection.DISCONNECTED, ''
        connection.disconnected_at = timezone.now()
        connection.save()
        settings_row = get_settings()
        SocialPost.objects.filter(connection=connection, status=SocialPost.PENDING).update(
            status=SocialPost.FAILED, attempts=settings_row.max_attempts, last_error="Page déconnectée.")
        _audit(user, 'SOCIAL_DISCONNECTED', connection)


def _lock_connection(organization_id) -> None:
    """Verrou de ligne (ADR 0009 D9) de la connexion de l'organisation, si elle existe ; première instruction."""
    pk = SocialConnection.objects.filter(organization_id=organization_id).values_list('pk', flat=True).first()
    if pk is not None:
        try:
            lock_row(SocialConnection, pk)
        except LockTargetMissing:
            pass


def _active_connection(organization_id) -> SocialConnection:
    connection = SocialConnection.objects.filter(organization_id=organization_id, status=SocialConnection.ACTIVE).first()
    if connection is None:
        raise NotFound("Aucune page connectée pour cette organisation.")
    return connection


# --- Publications ---------------------------------------------------------------------------------------------

def posts_of(user, organization_id, status=None):
    _authorize(user, organization_id)
    queryset = SocialPost.objects.filter(organization_id=organization_id)
    if status:
        if status not in dict(SocialPost.STATUS_CHOICES):
            raise ValidationError({'status': ["Valeurs admises : PENDING, SENT, FAILED."]})
        queryset = queryset.filter(status=status)
    return queryset.order_by('-created_at', 'id')


def retry_post(user, organization_id, post_id) -> SocialPost:
    _authorize(user, organization_id)
    with transaction.atomic():
        try:
            lock_row(SocialPost, post_id)
        except LockTargetMissing:
            raise NotFound("Publication introuvable.") from None
        post = SocialPost.objects.filter(pk=post_id, organization_id=organization_id).first()
        if post is None:
            raise NotFound("Publication introuvable.")
        if post.status != SocialPost.FAILED:
            raise CodedAPIException("Seule une publication en échec peut être relancée.", 'post_not_retryable', 409)
        if not SocialConnection.objects.filter(pk=post.connection_id, status=SocialConnection.ACTIVE).exists():
            raise CodedAPIException("La page n'est plus connectée.", 'page_disconnected', 409)
        post.status, post.attempts, post.next_attempt_at, post.last_error = SocialPost.PENDING, 0, None, ''
        post.save(update_fields=['status', 'attempts', 'next_attempt_at', 'last_error', 'updated_at'])
    return post


def on_content_published(content_type, content_id, organization_id, sponsored=False) -> bool:
    """Abonné d'outbox : met le contenu en file si l'organisation a une page active qui le souhaite. Idempotent."""
    connection = SocialConnection.objects.filter(
        organization_id=organization_id, status=SocialConnection.ACTIVE).first()
    if connection is None or not connection.wants(content_type):
        return False
    _, created = SocialPost.objects.get_or_create(
        connection=connection, content_type=content_type, content_id=content_id,
        defaults={'organization_id': organization_id, 'sponsored': bool(sponsored)},
    )
    return created


def _claimable(config, now):
    """Publications à envoyer : en attente, en échec sous le plafond, ou en envoi depuis trop longtemps (exécution
    interrompue : reprise)."""
    stale = now - timedelta(minutes=config.sending_timeout_minutes)
    return Q(
        Q(status=SocialPost.PENDING) | Q(status=SocialPost.FAILED, attempts__lt=config.max_attempts),
        Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now),
    ) | Q(status=SocialPost.SENDING, claimed_at__lt=stale, attempts__lt=config.max_attempts)


def publish_pending(now=None, provider=None) -> dict:
    """Envoie les publications en attente et reprend les échecs et les envois périmés sous le plafond de tentatives.
    Idempotent et sûr en cas de chevauchement de deux exécutions : chaque publication est d'abord prise en charge par
    un `UPDATE` conditionnel (statut `SENDING` + jeton), l'appel réseau n'a lieu que pour l'exécution qui l'a obtenue."""
    now = now or timezone.now()
    config = get_settings()
    provider = provider or get_provider()
    counts = {'sent': 0, 'failed': 0, 'skipped': 0}
    due = SocialPost.objects.filter(_claimable(config, now)).order_by('created_at', 'id').values_list('pk', flat=True)
    for post_id in list(due[:config.batch_size]):
        result = _send_one(post_id, now, config, provider)
        counts[result] += 1
    return counts


def _claim(post_id, now, config):
    """Prend la publication en charge ; renvoie le jeton, ou None si une autre exécution l'a déjà prise."""
    token = uuid.uuid4().hex
    taken = SocialPost.objects.filter(_claimable(config, now), pk=post_id).update(
        status=SocialPost.SENDING, claim_token=token, claimed_at=now, attempts=F('attempts') + 1)
    return token if taken else None


def _finish(post_id, token, **values) -> bool:
    """Clôt l'envoi si cette exécution en est toujours propriétaire (jeton inchangé)."""
    return bool(SocialPost.objects.filter(pk=post_id, status=SocialPost.SENDING, claim_token=token).update(
        claim_token='', claimed_at=None, **values))


def _fail(post_id, token, message, now, config, final=False) -> str:
    values = {'status': SocialPost.FAILED, 'last_error': message[:255],
              'next_attempt_at': now + timedelta(minutes=config.retry_delay_minutes)}
    if final:  # inutile de réessayer (page déconnectée, contenu retiré)
        values['attempts'] = config.max_attempts
    _finish(post_id, token, **values)
    return 'failed'


def _send_one(post_id, now, config, provider) -> str:
    token = _claim(post_id, now, config)
    if token is None:
        return 'skipped'
    post = SocialPost.objects.select_related('connection').get(pk=post_id)
    connection = post.connection
    if connection.status != SocialConnection.ACTIVE:
        return _fail(post_id, token, "Page déconnectée.", now, config, final=True)
    try:
        message, link = content.build(post.content_type, post.content_id, post.sponsored)
    except content.ContentUnavailable as exc:
        return _fail(post_id, token, str(exc), now, config, final=True)
    try:  # appel réseau hors transaction et hors verrou
        external_id = provider.publish(page_id=connection.page_id, token=crypto.decrypt(connection.token_encrypted),
                                       message=message, link=link)
    except SocialDeliveryError as exc:
        return _fail(post_id, token, str(exc) or "Échec de la publication.", now, config)
    _finish(post_id, token, status=SocialPost.SENT, external_id=external_id[:100], message=message,
            sent_at=now, last_error='', next_attempt_at=None)
    return 'sent'

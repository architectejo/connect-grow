"""Suivi et fil de publications (DEMO-A). Toute la logique métier est ici ; les vues restent fines.

Ce module lit `identity` et `marketplace` uniquement par leur `services.py` (jamais leurs modèles). La visibilité
publique d'une cible est UNE règle (`get_public_target`) : suivre et lire la page répondent le même 404 neutre.
"""
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.common.exception_handler import CodedAPIException
from apps.common.utils import day_bounds, parse_uuid
from apps.identity import services as identity_services
from apps.marketplace import services as marketplace_services
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from .models import Follow, FollowSettings, Post

PATH_TYPES = {'organization': CONTEXT_ORGANIZATION, 'provider': CONTEXT_PROVIDER}
POST_CAPABILITY = 'offer.edit'  # propriétaire, administrateur, éditeur
NOT_FOUND_MESSAGE = "Page introuvable."
CLAIM_CHUNK = 500


def get_settings() -> FollowSettings:
    return FollowSettings.get_solo()


def not_found() -> NotFound:
    return NotFound(NOT_FOUND_MESSAGE)


def parse_target(path_type, context_id):
    """`(type, uuid)` depuis le chemin ; 404 neutre si le type ou l'UUID est invalide."""
    context_type = PATH_TYPES.get(path_type)
    parsed = parse_uuid(context_id)
    if context_type is None or parsed is None:
        raise not_found()
    return context_type, parsed


# --- Visibilité publique ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PublicTarget:
    summary: object  # identity.services.SellerSummary
    active_offers_count: int
    organization: object = None  # instance lue via identity.services (organisations seulement)


def get_public_target(context_type, context_id) -> Optional[PublicTarget]:
    """Cible suivable et visible, ou `None` (inconnue, suspendue, archivée, masquée, en revue, sans administration,
    prestataire sans offre publique). L'appelant répond alors le même 404 neutre."""
    profile = marketplace_services.get_public_seller_profile(context_type, context_id)
    if profile is None:
        return None
    organization = None
    if context_type == CONTEXT_ORGANIZATION:
        # Annuaire public d'`identity` : organisation ACTIVE, visible, hors revue de création, avec propriétaire actif.
        organization = identity_services.public_organizations_queryset({}).filter(pk=context_id).first()
        if organization is None:
            return None
    return PublicTarget(profile.summary, profile.active_offers_count, organization)


def require_public_target(context_type, context_id) -> PublicTarget:
    target = get_public_target(context_type, context_id)
    if target is None:
        raise not_found()
    return target


# --- Suivi --------------------------------------------------------------------------------------------------

def followers_count(context_type, context_id) -> int:
    return Follow.objects.filter(context_type=context_type, context_id=context_id).count()


def count_new_followers_by_day(context_type, context_id, start, end) -> dict:
    """`{jour: n}` des abonnements pris entre `start` et `end` (inclus) et TOUJOURS actifs. Compte agrégé seulement.
    Regroupement en Python : portable sans tables de fuseaux MySQL."""
    rows = Follow.objects.filter(
        context_type=context_type, context_id=context_id,
        created_at__gte=day_bounds(start)[0], created_at__lt=day_bounds(end)[1],
    ).values_list('created_at', flat=True)
    counts = {}
    for created_at in rows.iterator():
        day = timezone.localtime(created_at).date()
        counts[day] = counts.get(day, 0) + 1
    return counts


def is_own_context(user_id, context_type, context_id) -> bool:
    """Le compte est membre actif de l'organisation ou titulaire du prestataire."""
    return (context_type, context_id) in identity_services.get_user_context_roles(user_id)


def get_follow(user_id, context_type, context_id) -> Optional[Follow]:
    return Follow.objects.filter(user_id=user_id, context_type=context_type, context_id=context_id).first()


def follow(user, context_type, context_id) -> Follow:
    """Suit la cible. IDEMPOTENT : un abonnement existant est renvoyé tel quel (aucun doublon, aucune erreur)."""
    require_public_target(context_type, context_id)
    if is_own_context(user.pk, context_type, context_id):
        raise CodedAPIException(
            "Vous ne pouvez pas suivre votre propre organisation ou votre propre profil.", 'cannot_follow_own_context',
        )
    existing = get_follow(user.pk, context_type, context_id)
    if existing is not None:
        return existing
    if Follow.objects.filter(user_id=user.pk).count() >= get_settings().max_follows_per_account:
        raise CodedAPIException(
            "Vous avez atteint le nombre maximal d'abonnements.", 'follow_limit_reached', status.HTTP_409_CONFLICT,
        )
    try:
        with transaction.atomic():
            return Follow.objects.create(user_id=user.pk, context_type=context_type, context_id=context_id)
    except IntegrityError:  # deux requêtes simultanées : l'autre a gagné
        return get_follow(user.pk, context_type, context_id)


def unfollow(user, context_type, context_id) -> None:
    """Ne plus suivre. IDEMPOTENT : sans abonnement, rien ne se passe."""
    Follow.objects.filter(user_id=user.pk, context_type=context_type, context_id=context_id).delete()


def set_notify_posts(user, context_type, context_id, notify_posts) -> Follow:
    row = get_follow(user.pk, context_type, context_id)
    if row is None:
        raise CodedAPIException(
            "Vous ne suivez pas cette page.", 'not_following', status.HTTP_404_NOT_FOUND,
        )
    if row.notify_posts != notify_posts:
        row.notify_posts = notify_posts
        row.save(update_fields=['notify_posts', 'updated_at'])
    return row


def list_follows(user_id, context_type=None):
    queryset = Follow.objects.filter(user_id=user_id)
    if context_type:
        queryset = queryset.filter(context_type=context_type)
    return queryset.order_by('-created_at', 'id')


def describe_targets(follows) -> dict:
    """`{(type, id): (SellerSummary|None, is_available)}` pour une page d'abonnements, par lot (3 requêtes)."""
    keys = [(row.context_type, row.context_id) for row in follows]
    flags = identity_services.get_seller_context_public_flags(keys)
    summaries = identity_services.get_seller_summaries([key for key in keys if flags.get(key)])
    return {key: (summaries.get(key), bool(flags.get(key)) and key in summaries) for key in keys}


# --- Fil de publications ------------------------------------------------------------------------------------

def public_posts(context_type, context_id):
    return Post.objects.filter(context_type=context_type, context_id=context_id).order_by('-created_at', 'id')


def posts_count(context_type, context_id) -> int:
    return Post.objects.filter(context_type=context_type, context_id=context_id).count()


def ensure_can_post(user, organization_id) -> None:
    identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, POST_CAPABILITY)


def create_post(user, organization_id, *, body, image=None) -> Post:
    """Publie dans le fil d'une organisation (`offer.edit`). Autorisation par objet d'après le rôle réel, refaite sous
    transaction ; plafond sur 24 h ; trace d'audit ; événement `follows.post_published` (sans donnée personnelle)."""
    ensure_can_post(user, organization_id)
    settings_row = get_settings()
    with transaction.atomic():
        identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, POST_CAPABILITY)
        since = timezone.now() - timedelta(hours=24)
        recent = Post.objects.filter(
            context_type=CONTEXT_ORGANIZATION, context_id=organization_id, created_at__gte=since,
        ).count()
        if recent >= settings_row.max_posts_per_day:
            raise CodedAPIException(
                "Cette organisation a atteint le nombre maximal de publications pour aujourd'hui.",
                'post_limit_reached', status.HTTP_429_TOO_MANY_REQUESTS,
            )
        post = Post(
            context_type=CONTEXT_ORGANIZATION, context_id=organization_id, author_id=user.pk, body=body,
        )
        if image is not None:
            post.image = image
        post.save()
        record_audit(
            user, 'ORG_POST_CREATED', target=post, context=(CONTEXT_ORGANIZATION, organization_id),
        )
        publish_event(
            'follows.post_published', aggregate_type='organization', aggregate_id=organization_id,
            payload={
                'context_type': CONTEXT_ORGANIZATION, 'context_id': str(organization_id), 'post_id': str(post.pk),
            },
        )
    return post


def delete_post(user, organization_id, post_id) -> None:
    identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, POST_CAPABILITY)
    with transaction.atomic():
        identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, POST_CAPABILITY)
        post = Post.objects.filter(
            pk=post_id, context_type=CONTEXT_ORGANIZATION, context_id=organization_id,
        ).first()
        if post is None:
            raise CodedAPIException(
                "Publication introuvable.", 'post_not_found', status.HTTP_404_NOT_FOUND,
            )
        record_audit(
            user, 'ORG_POST_DELETED', target=post, context=(CONTEXT_ORGANIZATION, organization_id),
        )
        post.delete()


# --- Notifications (appelé par l'abonné de `notifications`) ---------------------------------------------------

def claim_post_notification_recipients(context_type, context_id) -> list:
    """Comptes à notifier d'une nouvelle publication, UNE FOIS par fenêtre et par abonnement (anti-spam) : abonnements
    avec `notify_posts` dont la dernière notification est absente ou plus ancienne que la fenêtre. Marque aussitôt
    `last_notified_at` ; à appeler dans la transaction qui crée les notifications. Cible non publique : personne.

    Un suivi dont le compte n'existe plus est ignoré et n'est pas marqué : il ferait échouer l'avis de tous les autres
    (`identity.services.get_existing_account_ids`)."""
    if get_public_target(context_type, context_id) is None:
        return []
    now = timezone.now()
    threshold = now - timedelta(hours=get_settings().notification_window_hours)
    rows = list(
        Follow.objects.filter(context_type=context_type, context_id=context_id, notify_posts=True)
        .filter(Q(last_notified_at__isnull=True) | Q(last_notified_at__lte=threshold))
        .values_list('pk', 'user_id')
    )
    existing = set(identity_services.get_existing_account_ids(user_id for _, user_id in rows))
    rows = [(pk, user_id) for pk, user_id in rows if user_id in existing]
    for start in range(0, len(rows), CLAIM_CHUNK):
        Follow.objects.filter(pk__in=[pk for pk, _ in rows[start:start + CLAIM_CHUNK]]).update(last_notified_at=now)
    return [user_id for _, user_id in rows]


# --- Purge (événement `identity.seller_context_removed`) -------------------------------------------------------

def purge_seller_context(context_type, context_id) -> int:
    """Compte supprimé (`USER`) : ses abonnements ; prestataire supprimé (`PROVIDER`) : ses abonnés. Idempotent."""
    parsed = parse_uuid(context_id)
    if parsed is None:
        return 0
    if context_type == 'USER':
        deleted, _ = Follow.objects.filter(user_id=parsed).delete()
    elif context_type == CONTEXT_PROVIDER:
        deleted, _ = Follow.objects.filter(context_type=CONTEXT_PROVIDER, context_id=parsed).delete()
    else:
        return 0
    return deleted

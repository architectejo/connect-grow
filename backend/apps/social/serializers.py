"""Sérialisation de `social`. Le jeton n'apparaît dans AUCUNE réponse."""
from rest_framework import serializers

from apps.common.presentation import iso

from .models import SocialConnection, SocialPost


class ConnectInput(serializers.Serializer):
    # Au moins un caractère alphanumérique ou « _ » : jamais « . » ni « .. » ni « - » seuls (chemin d'URL).
    page_id = serializers.RegexField(r'^(?=.*[0-9A-Za-z_])[0-9A-Za-z_.-]+$', max_length=64)
    page_name = serializers.CharField(max_length=150)
    access_token = serializers.CharField(min_length=10, max_length=1000, write_only=True, trim_whitespace=True)
    publish_events = serializers.BooleanField(required=False)
    publish_campaigns = serializers.BooleanField(required=False)
    publish_jobs = serializers.BooleanField(required=False)


class OptionsInput(serializers.Serializer):
    publish_events = serializers.BooleanField(required=False)
    publish_campaigns = serializers.BooleanField(required=False)
    publish_jobs = serializers.BooleanField(required=False)


def connection_body(connection):
    if connection is None:
        return {'connected': False, 'status': 'NONE', 'page': None,
                'options': {'publish_events': False, 'publish_campaigns': False, 'publish_jobs': False}}
    active = connection.status == SocialConnection.ACTIVE
    return {
        'connected': active, 'status': connection.status,
        'page': {'id': connection.page_id, 'name': connection.page_name} if active else None,
        'options': {'publish_events': connection.publish_events, 'publish_campaigns': connection.publish_campaigns,
                    'publish_jobs': connection.publish_jobs},
        'connected_at': iso(connection.connected_at), 'disconnected_at': iso(connection.disconnected_at),
    }


def post_body(post):
    return {
        'id': str(post.pk), 'content_type': post.content_type, 'content_id': str(post.content_id),
        'sponsored': post.sponsored, 'status': post.status, 'attempts': post.attempts, 'error': post.last_error,
        'external_id': post.external_id, 'message': post.message, 'sent_at': iso(post.sent_at),
        'next_attempt_at': iso(post.next_attempt_at), 'created_at': iso(post.created_at),
    }

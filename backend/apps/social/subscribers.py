"""Abonnés de `social` aux événements de publication (ADR 0003). Charges utiles : UUID seulement."""
from apps.common.utils import parse_uuid
from apps.platform_core.registry import PermanentEventError, subscribe

from . import services
from .models import CONTENT_CAMPAIGN, CONTENT_EVENT, CONTENT_JOB


def _handle(event, content_type, content_key, org_key):
    payload = event.payload or {}
    content_id, organization_id = parse_uuid(payload.get(content_key)), parse_uuid(payload.get(org_key))
    if content_id is None or organization_id is None:
        raise PermanentEventError("charge utile invalide")
    services.on_content_published(content_type, content_id, organization_id, bool(payload.get('sponsored', False)))


@subscribe('events.event_published', name='social.queue_event_post')
def queue_event_post(event):
    if (event.payload or {}).get('organizer_context_type') != 'ORGANIZATION':
        return
    _handle(event, CONTENT_EVENT, 'event_id', 'organizer_context_id')


@subscribe('campaigns.campaign_published', name='social.queue_campaign_post')
def queue_campaign_post(event):
    _handle(event, CONTENT_CAMPAIGN, 'campaign_id', 'organization_id')


@subscribe('jobs.offer_published', name='social.queue_job_post')
def queue_job_post(event):
    _handle(event, CONTENT_JOB, 'offer_id', 'organization_id')

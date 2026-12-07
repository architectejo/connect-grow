"""Abonnés de `tenders` aux événements de domaine (ADR 0003). N'appellent que leurs propres services."""
from apps.platform_core.registry import PermanentEventError, subscribe

from . import services


@subscribe('identity.seller_context_removed', name='tenders.purge_seller_context')
def purge_seller_context(event):
    try:
        context_type, context_id = event.payload['context_type'], event.payload['context_id']
    except (KeyError, TypeError) as exc:
        raise PermanentEventError("charge utile invalide") from exc
    services.purge_context(context_type, context_id)

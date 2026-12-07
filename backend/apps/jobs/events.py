"""Abonnés de `jobs` aux événements de domaine (ADR 0003). N'appellent que leurs propres services."""
from apps.platform_core.registry import PermanentEventError, subscribe

from . import services


@subscribe('identity.seller_context_removed', name='jobs.purge_account_applications')
def purge_account_applications(event):
    try:
        context_type, context_id = event.payload['context_type'], event.payload['context_id']
    except (KeyError, TypeError) as exc:
        raise PermanentEventError("charge utile invalide") from exc
    if context_type == 'USER':
        services.purge_account(context_id)

"""Signaux internes à `notifications` (le service ne dépend pas de Channels)."""
from django.dispatch import Signal

# Arguments : `user_id`. Mise à jour en lot (`update`), que `post_save` ne voit pas.
notifications_changed = Signal()

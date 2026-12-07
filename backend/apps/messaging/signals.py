"""Signaux internes à `messaging` (le service ne dépend pas de Channels)."""
from django.dispatch import Signal

# Arguments : `conversation`.
conversation_read = Signal()

"""Fournisseurs de publication. `fake` (défaut) ne contacte personne ; `meta` appelle l'API Graph de Meta
(NON TESTÉ, jamais utilisé en démo : à valider avec une vraie page avant activation)."""
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)


class SocialDeliveryError(Exception):
    pass


class SocialProvider:
    def publish(self, *, page_id: str, token: str, message: str, link: str) -> str:
        """Publie et renvoie l'identifiant externe ; lève SocialDeliveryError."""
        raise NotImplementedError


class FakeSocialProvider(SocialProvider):
    sent = []  # consultable dans les tests
    fail_with = None  # message d'erreur à simuler

    def publish(self, *, page_id, token, message, link):
        if self.fail_with:
            raise SocialDeliveryError(self.fail_with)
        self.sent.append({'page_id': page_id, 'message': message, 'link': link})
        logger.info("[social fake] page %s : %s", page_id, message)
        return f'fake_{page_id}_{len(self.sent)}'


class MetaGraphProvider(SocialProvider):
    """NON TESTÉ : POST /{page-id}/feed de l'API Graph. Nécessite un jeton de page longue durée."""

    def publish(self, *, page_id, token, message, link):
        version = getattr(settings, 'META_GRAPH_VERSION', 'v19.0')
        body = urllib.parse.urlencode({'message': message, 'link': link, 'access_token': token}).encode('utf-8')
        request = urllib.request.Request(f'https://graph.facebook.com/{version}/{page_id}/feed', data=body, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
                return str(json.load(response).get('id', ''))
        except (urllib.error.URLError, ValueError, OSError) as exc:
            raise SocialDeliveryError("Échec de l'appel à l'API de la page.") from exc  # jamais le jeton dans l'erreur


def get_provider() -> SocialProvider:
    if getattr(settings, 'SOCIAL_PROVIDER', 'fake') == 'meta':
        return MetaGraphProvider()
    return FakeSocialProvider()

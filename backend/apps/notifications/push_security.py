"""Garde-fous de l'endpoint Web Push (SSRF aveugle) : l'endpoint est fourni par le client et le serveur y poste.

- à l'abonnement : HTTPS, hôte sur liste blanche de services push, ni adresse IP littérale, ni identifiants, port 443 ;
- à l'envoi : résolution DNS et refus des adresses non publiques (privées, loopback, link-local, réservées) ;
- aucune redirection suivie, délai maximal (`PywebpushProvider`)."""
import ipaddress
import socket
from urllib.parse import urlsplit

from django.conf import settings

DEFAULT_ALLOWED_HOSTS = (
    'fcm.googleapis.com', '*.push.services.mozilla.com', '*.push.apple.com', '*.notify.windows.com',
)


class EndpointRefused(ValueError):
    """Endpoint refusé ; le message est destiné à l'utilisateur (français)."""


def allowed_hosts():
    return tuple(getattr(settings, 'WEBPUSH_ALLOWED_HOSTS', DEFAULT_ALLOWED_HOSTS))


def _host_allowed(host: str) -> bool:
    for pattern in allowed_hosts():
        pattern = pattern.lower()
        if pattern.startswith('*.'):
            if host.endswith(pattern[1:]) and len(host) > len(pattern) - 1:
                return True
        elif host == pattern:
            return True
    return False


def validate_endpoint(url: str) -> str:
    """Contrôle statique (sans réseau). Renvoie l'URL ou lève `EndpointRefused`."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise EndpointRefused("Adresse de notification invalide.") from None
    if parts.scheme != 'https':
        raise EndpointRefused("L'endpoint doit utiliser HTTPS.")
    host = (parts.hostname or '').lower().rstrip('.')
    if not host or parts.username or parts.password:
        raise EndpointRefused("Adresse de notification invalide.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise EndpointRefused("Une adresse IP n'est pas acceptée comme service de notification.")
    if port not in (None, 443):
        raise EndpointRefused("Port non autorisé pour le service de notification.")
    if not _host_allowed(host):
        raise EndpointRefused("Ce service de notification n'est pas pris en charge.")
    return url


def assert_public_host(url: str) -> None:
    """Résout le DNS juste avant l'envoi : toute adresse non publique refuse l'envoi."""
    host = (urlsplit(url).hostname or '').lower()
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        raise EndpointRefused("Service de notification introuvable.") from None
    if not infos:
        raise EndpointRefused("Service de notification introuvable.")
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise EndpointRefused("Adresse de service de notification non publique.")

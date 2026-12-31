"""Briques communes des vues de paiement : clé d'idempotence, en-têtes, pagination, entrée du paiement."""
import ipaddress
import re

from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination

IDEMPOTENCY_RE = re.compile(r'^[A-Za-z0-9_:.\-]{8,100}$')
MSISDN_RE = re.compile(r'^\+243\d{9}$')
MOBILE_METHODS = ('MPESA', 'ORANGE_MONEY', 'AIRTEL_MONEY')


def normalize_ip(ip) -> str:
    """Adresse de regroupement des compteurs : IPv4 telle quelle, IPv6 réduite à son préfixe /64 (un abonné reçoit au
    moins un /64 : sans cela, il changerait d'adresse à volonté), IPv6 « mappée » ramenée à l'IPv4."""
    try:
        addr = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return 'invalid'
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f'{addr}/64', strict=False))
    return str(addr)


class WebhookThrottle(AnonRateThrottle):
    """Ne sert plus de limiteur (un appel signé valide ne doit jamais être refusé) : fournit l'identité réseau
    normalisée au compteur d'échecs de signature de `services.handle_webhook`."""
    scope = 'payments_webhook'
    rate = '600/min'

    def get_ident(self, request):
        return normalize_ip(super().get_ident(request))


class PurchaseThrottle(UserRateThrottle):
    scope = 'purchase_create'
    rate = '30/hour'  # rejeux compris


def idempotency_key(request) -> str:
    key = request.META.get('HTTP_IDEMPOTENCY_KEY', '')
    if not IDEMPOTENCY_RE.match(key):
        raise CodedAPIException("En-tête Idempotency-Key absent ou invalide.", 'idempotency_key_required', 400)
    return key


def reject_amount(data):
    """Le montant n'est JAMAIS accepté du client."""
    if 'amount' in data or 'total_amount' in data or 'price' in data:
        raise CodedAPIException("Le montant n'est pas accepté : il est fixé par le serveur.", 'amount_not_accepted', 400)


def payment_input(data):
    """Valide le bloc `payment` du corps. Le montant n'est JAMAIS accepté du client. Renvoie (method, msisdn)."""
    reject_amount(data)
    payment = data.get('payment')
    if not isinstance(payment, dict):
        raise CodedAPIException({'payment': ["Ce champ est obligatoire."]}, 'invalid', 400)
    method, msisdn = payment.get('method'), payment.get('msisdn', '')
    errors = {}
    if method not in ('MPESA', 'ORANGE_MONEY', 'AIRTEL_MONEY', 'CARD'):
        errors['method'] = ["Moyen de paiement non accepté."]
    elif method in MOBILE_METHODS and not (isinstance(msisdn, str) and MSISDN_RE.match(msisdn)):
        errors['msisdn'] = ["Numéro invalide (format +243XXXXXXXXX)."]
    if errors:
        raise CodedAPIException({'payment': errors}, 'invalid', 400)
    return method, msisdn if isinstance(msisdn, str) else ''


def no_store(response):
    response['Cache-Control'] = 'private, no-store'
    return response


def replayed(response, created):
    if not created:
        response['Idempotent-Replayed'] = 'true'
    return response


def paginated(view, queryset, fn=None, *, fn_page=None):
    """Réponse paginée standard `{count, next, previous, results}` d'un queryset ordonné. `fn_page` reçoit la page entière
    (lectures par lot) à la place de `fn`, appelée ligne par ligne."""
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, view.request, view=view)
    return no_store(paginator.get_paginated_response(
        fn_page(page) if fn_page is not None else [fn(item) for item in page]))


def ok(data, status=200):
    return no_store(Response(data, status=status))

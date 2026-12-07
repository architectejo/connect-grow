"""Briques communes des vues de paiement : clé d'idempotence, en-têtes, pagination, entrée du paiement."""
import re

from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination

IDEMPOTENCY_RE = re.compile(r'^[A-Za-z0-9_:.\-]{8,100}$')
MSISDN_RE = re.compile(r'^\+243\d{9}$')
MOBILE_METHODS = ('MPESA', 'ORANGE_MONEY', 'AIRTEL_MONEY')


class WebhookThrottle(AnonRateThrottle):
    scope = 'payments_webhook'
    rate = '600/min'


class PurchaseThrottle(UserRateThrottle):
    scope = 'purchase_create'
    rate = '30/hour'  # rejeux compris


def idempotency_key(request) -> str:
    key = request.META.get('HTTP_IDEMPOTENCY_KEY', '')
    if not IDEMPOTENCY_RE.match(key):
        raise CodedAPIException("En-tête Idempotency-Key absent ou invalide.", 'idempotency_key_required', 400)
    return key


def payment_input(data):
    """Valide le bloc `payment` du corps. Le montant n'est JAMAIS accepté du client. Renvoie (method, msisdn)."""
    if 'amount' in data or 'total_amount' in data or 'price' in data:
        raise CodedAPIException("Le montant n'est pas accepté : il est fixé par le serveur.", 'amount_not_accepted', 400)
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


def paginated(view, queryset, fn):
    """Réponse paginée standard `{count, next, previous, results}` d'un queryset ordonné."""
    paginator = StandardPagination()
    page = paginator.paginate_queryset(queryset, view.request, view=view)
    return no_store(paginator.get_paginated_response([fn(item) for item in page]))


def ok(data, status=200):
    return no_store(Response(data, status=status))

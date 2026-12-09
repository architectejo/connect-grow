"""Format d'erreur de l'API : toute erreur non liée à un champ a pour corps
`{"detail": "<message en français>", "code": "<code_machine>"}` (ADR 0004, section 7).

Additif : les erreurs de validation de champs gardent le format DRF (`{"champ": ["message"]}`).
"""
import math

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, Throttled
from rest_framework.views import exception_handler as drf_exception_handler


class CodedAPIException(APIException):
    """Refus métier portant un code machine stable que le front peut interpréter.

    `extra` : champs additionnels du corps de réponse. Il ne doit JAMAIS contenir de donnée personnelle
    ou sensible (responsabilité de l'appelant : le corps est renvoyé tel quel au client).
    `extra` n'est fusionné que si `detail` est une chaîne (le corps est alors `{detail, code}`) ;
    avec un `detail` de type dict ou liste (corps de validation par champ), `extra` est refusé
    (`ValueError`) au lieu d'être ignoré silencieusement.
    """

    status_code = status.HTTP_400_BAD_REQUEST

    # Champs réservés : `extra` ne peut pas écraser `detail` ni `code`.
    RESERVED_EXTRA_KEYS = ('detail', 'code')

    def __init__(self, detail, code, status_code=None, wait=None, extra=None):
        if status_code is not None:
            self.status_code = status_code
        # `wait` (secondes) : DRF en fait l'en-tête `Retry-After` de la réponse (429).
        self.wait = wait
        if extra and isinstance(detail, (dict, list, tuple)):
            raise ValueError("`extra` n'est pris en charge que si `detail` est une chaîne.")
        # `extra` : champs additionnels du corps (`{detail, code, **extra}`), ex. `{"payment_id": ...}`.
        extra = dict(extra or {})
        clash = [k for k in self.RESERVED_EXTRA_KEYS if k in extra]
        if clash:
            raise ValueError(f"`extra` ne peut pas redéfinir {', '.join(clash)}.")
        self.extra = extra
        super().__init__(detail=detail, code=code)


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    data = response.data
    if isinstance(exc, Throttled) and isinstance(data, dict):
        data['detail'] = throttled_message(exc.wait)
        if exc.wait:
            # C0-429 : la durée exacte de la fenêtre n'est pas divulguée (arrondie à la minute supérieure).
            response['Retry-After'] = str(throttled_retry_after(exc.wait))
    if isinstance(data, dict) and 'detail' in data and 'code' not in data:
        code = _code_of(exc)
        if code:
            data['code'] = code
    if isinstance(exc, CodedAPIException) and exc.extra and isinstance(data, dict):
        for key, value in exc.extra.items():
            data[key] = value
    return response


RETRY_AFTER_STEP_SECONDS = 60


def throttled_retry_after(wait):
    """Délai annoncé en en-tête `Retry-After` : arrondi à la minute supérieure, jamais la durée exacte."""
    seconds = int(math.ceil(wait))
    return max(1, -(-seconds // RETRY_AFTER_STEP_SECONDS)) * RETRY_AFTER_STEP_SECONDS


def throttled_message(wait=None):
    """Message français générique d'une requête ralentie : aucune durée n'est citée (C0-429, contrat §7.5)."""
    return "Requête ralentie. Réessayez dans quelques instants."


def _code_of(exc):
    # Les exceptions Django sont converties par DRF en NotFound / PermissionDenied.
    if isinstance(exc, Http404):
        return NotFound.default_code
    if isinstance(exc, DjangoPermissionDenied):
        return PermissionDenied.default_code
    if isinstance(exc, APIException):
        codes = exc.get_codes()
        code = codes.get('detail') if isinstance(codes, dict) else codes
        return code if isinstance(code, str) else None
    return None

"""Réglages de la documentation OpenAPI (drf-spectacular, ADR 0007) : structure seulement, aucune donnée."""
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers
from rest_framework.generics import GenericAPIView


CONTEXT_HEADER_NAME = 'X-Context'
CONTEXT_PARAMETER = 'ActiveContext'
IDEMPOTENCY_HEADER_NAME = 'Idempotency-Key'
IDEMPOTENCY_MIN_LENGTH = 8
IDEMPOTENCY_MAX_LENGTH = 64

# Voie unique : à passer à `extend_schema(parameters=[IDEMPOTENCY_KEY_PARAMETER])` sur chaque
# opération qui exige la clé (obligatoire, 8 à 64 caractères). Aucun composant global : le paramètre
# n'est pas applicable à toutes les opérations.
IDEMPOTENCY_KEY_PARAMETER = OpenApiParameter(
    name=IDEMPOTENCY_HEADER_NAME,
    type={'type': 'string', 'minLength': IDEMPOTENCY_MIN_LENGTH, 'maxLength': IDEMPOTENCY_MAX_LENGTH},
    location=OpenApiParameter.HEADER,
    required=True,
    description="Clé d'idempotence (8 à 64 caractères) : un rejeu avec la même clé ne crée aucun doublon.",
)


def only_v1_endpoints(endpoints, **kwargs):
    """Ne garde que les routes de l'API versionnée `/api/v1/` (hors admin, schéma et documentation)."""
    skipped = ('/api/v1/schema/', '/api/v1/docs/')
    return [e for e in endpoints if e[0].startswith('/api/v1/') and not e[0].startswith(skipped)]


def add_context_header(result, generator, request, public):
    """Déclare `X-Context` (format `TYPE:uuid`) comme paramètre d'en-tête optionnel de chaque opération."""
    components = result.setdefault('components', {})
    components.setdefault('parameters', {})[CONTEXT_PARAMETER] = {
        'in': 'header',
        'name': CONTEXT_HEADER_NAME,
        'required': False,
        'schema': {'type': 'string', 'pattern': '^[A-Z_]+:[0-9a-fA-F-]{36}$'},
        'description': (
            "Contexte actif de la requête, au format `TYPE:uuid` (ex. `ORGANIZATION:<uuid>`). "
            "Absent : contexte personnel."
        ),
    }
    ref = {'$ref': f'#/components/parameters/{CONTEXT_PARAMETER}'}
    for item in result.get('paths', {}).values():
        for method, operation in item.items():
            if method in ('get', 'post', 'put', 'patch', 'delete'):
                operation.setdefault('parameters', []).append(ref)
    return result


class PayloadLibre(serializers.Serializer):
    """Charge utile non décrite champ par champ (vue APIView sans serializer) : objet JSON libre."""


class ConnecteAutoSchema(AutoSchema):
    """Une vue `APIView` sans serializer est documentée comme objet libre au lieu d'une erreur.

    Dette : décrire ces charges utiles avec `extend_schema` au fil des stories (le comportement des vues
    n'est pas modifié)."""

    def _get_serializer(self):
        view = self.view
        if not isinstance(view, GenericAPIView) and not any(
            callable(getattr(view, name, None)) or hasattr(view, name)
            for name in ('get_serializer', 'get_serializer_class', 'serializer_class')
        ):
            return PayloadLibre()
        return super()._get_serializer()

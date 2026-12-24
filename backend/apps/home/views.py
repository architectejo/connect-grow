"""Accueil public agrégé (PERF-1b) : vue fine, lecture anonyme et identique pour tous."""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle
from rest_framework.views import APIView

from apps.common.exception_handler import CodedAPIException

from . import services
from .serializers import HomeResponseSerializer


def parse_blocks(raw):
    """`blocks=a,b` : doublons ignorés ; valeur vide ou inconnue = 400 `invalid`."""
    if raw is None:
        return services.BLOCKS
    names = [part.strip() for part in raw.split(',')]
    if not raw.strip() or any(name not in services.BLOCKS for name in names):
        raise CodedAPIException({'blocks': [f"Valeurs admises : {', '.join(services.BLOCKS)}."]}, 'invalid', 400)
    return tuple(dict.fromkeys(names))


class HomeView(APIView):
    acting_context_exempt = "lecture publique, indépendante du demandeur"
    authentication_classes = []  # l'en-tête Authorization est ignoré : même réponse pour tous, un jeton périmé ne casse rien
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']
    # Limite générale des anonymes (`anon`, comme les autres routes) + limite propre à l'accueil (`home`), par IP.
    throttle_classes = [AnonRateThrottle, ScopedRateThrottle]
    throttle_scope = 'home'

    @extend_schema(
        parameters=[OpenApiParameter(
            'blocks', str, description="Blocs demandés, séparés par des virgules (défaut : tous). "
                                       "Valeurs : categories, cities, posts, events, campaigns, jobs.")],
        responses={200: HomeResponseSerializer},
        description="Données de l'accueil en un appel : aucune personnalisation, aucun bloc sponsorisé.",
    )
    def get(self, request):
        payload = services.build_home(request, parse_blocks(request.query_params.get('blocks')))
        if services.all_failed(payload):
            response = Response(
                {'detail': "L'accueil est momentanément indisponible. Réessayez dans un instant.",
                 'code': 'home_unavailable'}, status=503)
            response['Retry-After'] = '10'
            response['Cache-Control'] = 'no-store'
            return response
        response = Response(payload)
        if services.any_failed(payload):
            response['Cache-Control'] = 'no-store'
        return response

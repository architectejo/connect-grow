from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseNotFound
from django.utils.cache import patch_cache_control, patch_vary_headers

from rest_framework.throttling import SimpleRateThrottle

from .models import REQUEST_SETTINGS_CACHE


class RequestScopedCacheMiddleware:
    """Ouvre le mémo des réglages (singletons) pour la durée d'UNE requête (PERF-1) ; fermé en sortie, même en erreur."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = REQUEST_SETTINGS_CACHE.set({})
        try:
            return self.get_response(request)
        finally:
            REQUEST_SETTINGS_CACHE.reset(token)


class _ClientIdent(SimpleRateThrottle):
    """Sert seulement à lire l'IP cliente (`get_ident`, règle NUM_PROXIES) ; aucune limite n'est appliquée par cette classe."""

    rate = '1/s'


class AdminAccessMiddleware:
    """Protège `/admin/` (S-DONNÉES-1) : `ADMIN_ENABLED` faux ou IP absente de `ADMIN_ALLOWED_IPS` (si renseignée) = 404
    (l'existence de l'interface n'est pas révélée) ; les POST de connexion sont limités par IP et par heure
    (`ADMIN_LOGIN_MAX_PER_HOUR`, 429). L'IP vient de `NUM_PROXIES` comme pour les autres throttles."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith('/admin/'):
            ip = _ClientIdent().get_ident(request)
            allowed = getattr(settings, 'ADMIN_ALLOWED_IPS', [])
            if not getattr(settings, 'ADMIN_ENABLED', True) or (allowed and ip not in allowed):
                return HttpResponseNotFound()
            if request.method == 'POST' and request.path.rstrip('/').endswith('/login'):
                limit = getattr(settings, 'ADMIN_LOGIN_MAX_PER_HOUR', 10)
                key = f'admin-login:{ip}'
                cache.add(key, 0, 3600)
                try:
                    count = cache.incr(key)
                except ValueError:
                    cache.set(key, 1, 3600)
                    count = 1
                if count > limit:
                    response = HttpResponse("Trop de tentatives. Réessayez plus tard.", status=429, content_type='text/plain; charset=utf-8')
                    response['Retry-After'] = '3600'
                    return response
        return self.get_response(request)


# Référentiels publics, identiques pour tous les visiteurs (PERF-1) : villes, communes, catégories. Cache court partagé.
PUBLIC_REFERENCE_PREFIXES = (
    '/api/v1/marketplace/cities/', '/api/v1/marketplace/communes/', '/api/v1/marketplace/categories/',
    '/api/v1/home/',  # accueil agrégé (PERF-1b) : identique pour tous, jamais personnalisé
)
PUBLIC_REFERENCE_MAX_AGE = 60


class ApiCacheHeadersMiddleware:
    """En-têtes de cache de l'API (L0-10a-a, règle 10) : une réponse d'`/api/v1/` dépend de
    l'utilisateur (favori, masquage, droits). Aucun cache partagé ne doit la resservir à un tiers.

    - `Vary: Authorization, X-Context` sur toute réponse de l'API (fusionné avec le `Vary` existant, CORS
      compris) : le contexte actif (ADR 0006) change la réponse ;
    - `Cache-Control: no-store` si la requête porte `X-Context` (réponse dépendant du contexte) ;
    - `Cache-Control: private` si la requête porte un jeton ou si la réponse pose un cookie ;
    - référentiels publics (villes, communes, catégories) servis à un visiteur anonyme : `public, max-age=60`
      (PERF-1) ; jamais avec jeton, contexte ou cookie.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith('/api/v1/'):
            patch_vary_headers(response, ['Authorization', 'X-Context'])
            if 'HTTP_X_CONTEXT' in request.META:
                patch_cache_control(response, private=True, no_store=True)
            if request.META.get('HTTP_AUTHORIZATION') or response.cookies:
                patch_cache_control(response, private=True)
            elif (request.method in ('GET', 'HEAD') and response.status_code == 200
                    and request.path.startswith(PUBLIC_REFERENCE_PREFIXES) and not response.has_header('Cache-Control')):
                patch_cache_control(response, public=True, max_age=PUBLIC_REFERENCE_MAX_AGE)
        return response

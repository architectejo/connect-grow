"""Garde centrale des interrupteurs de fonctionnalités (L1-15) : écriture refusée sur une fonction coupée."""
from django.http import JsonResponse

from . import features


class FeatureSwitchMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in features.SAFE_METHODS and request.path.startswith('/api/v1/'):
            keys = features.feature_for_path(request.path, request.method)
            if keys and features.disabled_among(keys):
                response = JsonResponse({'detail': features.DISABLED_MESSAGE, 'code': 'feature_disabled'}, status=403)
                response['Cache-Control'] = 'private, no-store'
                return response
        return self.get_response(request)

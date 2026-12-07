"""Métadonnées de partage Open Graph (L1-09) : offre et vendeur publics. Lecture seule, sans compteur."""
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .stats_views import PublicSellerProfileView, SellerProfileThrottle


def _absolute(request, path):
    return request.build_absolute_uri(path) if path else None


def _payload(request, meta):
    return {
        'type': meta.type, 'title': meta.title, 'description': meta.description,
        'image': _absolute(request, meta.image_path), 'url': f"{services.get_public_site_url()}{meta.path}",
        'site_name': services.SITE_NAME, 'locale': services.SHARE_LOCALE, **meta.extra,
    }


class _ShareMetaView(APIView):
    """Public : aucune authentification lue, `X-Context` ignoré. Tout refus est le MÊME 404 (aucun oracle)."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [SellerProfileThrottle]
    CACHE_SECONDS = 60

    def respond(self, request, meta, not_found):
        if meta is None:
            raise NotFound(not_found)
        response = Response(_payload(request, meta))
        if not request.META.get('HTTP_X_CONTEXT') and not request.META.get('HTTP_AUTHORIZATION'):
            response['Cache-Control'] = f'public, max-age={self.CACHE_SECONDS}'
        return response


class OfferShareMetaView(_ShareMetaView):
    def get(self, request, pk):
        return self.respond(request, services.get_offer_share_meta(pk), "Annonce introuvable.")


class SellerShareMetaView(_ShareMetaView):
    def get(self, request, context_type, context_id):
        meta = services.get_seller_share_meta(PublicSellerProfileView.PATH_TYPES.get(context_type), context_id)
        return self.respond(request, meta, "Vendeur introuvable.")

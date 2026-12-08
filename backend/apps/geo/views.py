"""Vues de localisation (L1-10). Fines : la logique est dans `services.py`."""
from django.http import Http404
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.identity import services as identity_services
from apps.marketplace import services as marketplace_services

from . import services
from .models import TARGET_OFFER, TARGET_ORGANIZATION

EXEMPT_REASON = "localisation : autorisation par objet (propriétaire du contexte), ignore X-Context (ADR 0006 §6.4)"
TARGET_BY_KIND = {'offer': TARGET_OFFER, 'organization': TARGET_ORGANIZATION}


class ConsentInputSerializer(serializers.Serializer):
    granted = serializers.BooleanField()


class PointInputSerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)


class ConsentView(APIView):
    """`GET/PUT geo/consent/` : consentement du compte à la géolocalisation (révocable)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(services.consent_state(request.user))

    def put(self, request):
        data = ConsentInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(services.set_consent(request.user, data.validated_data['granted']))


def _authorize(user, kind, target_id, offer_capability, org_capability):
    """Autorise `user` sur la cible ; retourne le contexte d'audit `(type, id)`."""
    if kind not in TARGET_BY_KIND:
        raise Http404
    if kind == 'offer':
        info = marketplace_services.authorize_offer_by_id(user, target_id, offer_capability)
        return (info.seller_context_type, info.seller_context_id)
    identity_services.authorize_on(user, CONTEXT_ORGANIZATION, target_id, org_capability)
    return (CONTEXT_ORGANIZATION, target_id)


class PointView(APIView):
    """`PUT/DELETE geo/points/<offer|organization>/<uuid>/` : position (arrondie à l'écriture, jamais renvoyée)."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]

    def _context(self, request, kind, pk):
        return _authorize(request.user, kind, pk, marketplace_services.CAP_EDIT, 'org.edit_profile')

    def put(self, request, kind, pk):
        context = self._context(request, kind, pk)
        data = PointInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.set_point(
            request.user, TARGET_BY_KIND[kind], pk, data.validated_data['lat'], data.validated_data['lng'], context,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def delete(self, request, kind, pk):
        context = self._context(request, kind, pk)
        services.clear_point(request.user, TARGET_BY_KIND[kind], pk, context)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProvenanceView(APIView):
    """`GET geo/provenance/<offer|organization>/<uuid>/` : provenance agrégée, zones sous le seuil omises."""

    acting_context_exempt = EXEMPT_REASON
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, kind, pk):
        _authorize(request.user, kind, pk, marketplace_services.CAP_VIEW_INTERNAL, 'org.view_internal')
        return Response(services.provenance_stats(TARGET_BY_KIND[kind], pk))

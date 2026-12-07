"""Vues des statistiques de visibilité (`/api/v1/stats/`, L1-14). Capacité `stats.view` partout : d'après le contexte
actif pour « mes statistiques », d'après le contexte PROPRIÉTAIRE de l'objet pour une offre ou une promotion."""
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.common.contexts import DENY_RELATION, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.identity import services as identity_services
from apps.marketplace import services as marketplace_services
from apps.moderation.services import record_audit
from apps.payments import promotions_services

from . import reporting

CAPABILITY = 'stats.view'


def _days(request) -> int:
    raw = request.query_params.get('days', str(reporting.DEFAULT_PERIOD))
    if raw not in {str(choice) for choice in reporting.PERIOD_CHOICES}:
        raise CodedAPIException({'days': ["Valeurs acceptées : 7, 30 ou 90."]}, 'invalid', 400)
    return int(raw)


class StatsExportThrottle(UserRateThrottle):
    scope = 'stats_export'
    rate = '60/hour'


class _StatsView(identity_services.ActingContextMixin, APIView):
    """Les sous-classes autorisent PUIS construisent : `build(request, ...)` renvoie (rapport, contexte détenteur)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, **kwargs):
        report, holder = self.build(request, **kwargs)
        report['csv_export'] = {'allowed': reporting.csv_export_allowed(*holder)}
        response = Response(report)
        response['Cache-Control'] = 'private, no-store'
        return response


class _ExportMixin:
    throttle_classes = [StatsExportThrottle]

    def get(self, request, **kwargs):
        report, holder = self.build(request, **kwargs)  # permission d'abord, droit commercial ensuite (règle 2)
        if not reporting.csv_export_allowed(*holder):
            raise CodedAPIException("L'export CSV n'est pas compris dans votre plan actuel.", 'plan_required', 403)
        record_audit(request.user, 'STATS_EXPORTED', details=f"scope={report['scope']}", context=holder)
        response = HttpResponse(reporting.to_csv(report), content_type='text/csv; charset=utf-8')
        filename = f"statistiques-{report['scope']}-{timezone.localdate().isoformat()}.csv"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Cache-Control'] = 'private, no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class ContextStatsView(_StatsView):
    """`GET /stats/context/?days=7|30|90` : profil ou organisation du contexte actif (`X-Context`)."""

    def build(self, request):
        ctx = self.authorize_capability(CAPABILITY)
        days = _days(request)
        summary = identity_services.get_seller_summaries([(ctx.type, ctx.id)]).get((ctx.type, ctx.id))
        name = summary.display_name if summary else "Mon profil"
        return reporting.context_report(ctx.type, ctx.id, name, days), (ctx.type, ctx.id)


class OfferVisibilityStatsView(_StatsView):
    """`GET /stats/offers/<uuid>/?days=7|30|90`. L'en-tête `X-Context` est ignoré."""

    def build(self, request, pk):
        offer = marketplace_services.authorize_offer_by_id(request.user, pk, CAPABILITY)
        report = reporting.offer_report(offer, _days(request))
        return report, (offer.seller_context_type, offer.seller_context_id)


class PromotionStatsView(_StatsView):
    """`GET /stats/promotions/<uuid>/` : période payée. 404 pour un tiers. Aucun prix ni paiement exposé."""

    def build(self, request, pk):
        promotion = promotions_services.get_promotion_for_stats(pk)
        if promotion is None:
            raise NotFound("Promotion introuvable.")
        holder = (promotion.owner_context_type, promotion.owner_context_id)
        try:
            identity_services.authorize_on(request.user, *holder, CAPABILITY)
        except ContextDenied as exc:
            if exc.get_codes() == DENY_RELATION:
                raise NotFound("Promotion introuvable.") from None
            raise
        return reporting.promotion_report(promotion), holder


class ContextStatsExportView(_ExportMixin, ContextStatsView):
    pass


class OfferStatsExportView(_ExportMixin, OfferVisibilityStatsView):
    pass


class PromotionStatsExportView(_ExportMixin, PromotionStatsView):
    pass

"""Tableau de bord finance : `/api/v1/backoffice/finance/` (L1-15). Lecture seule, personnel financier."""
from django.http import HttpResponse
from rest_framework import permissions
from rest_framework.views import APIView

from . import finance_services as finance
from .api_helpers import no_store, ok


class _FinanceView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = "personnel : action de back-office hors contexte, droit Django exigé par le service"


class FinanceDashboardView(_FinanceView):
    """`GET ?from=&to=&group_by=day|month`."""

    def get(self, request):
        finance.ensure_can_view(request.user)
        return ok(finance.build_dashboard(request.query_params))


class FinanceExportView(_FinanceView):
    """`GET ?kind=payments|refunds|cases&from=&to=` : CSV ; droit d'export + seconde authentification."""

    def get(self, request):
        content, filename = finance.export_csv(request.user, request.query_params)
        response = HttpResponse(content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return no_store(response)

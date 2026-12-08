"""Seconde authentification du personnel : `/api/v1/backoffice/step-up/` (L1-15)."""
from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.moderation.services import record_audit
from apps.platform_core import features

from . import step_up

CHANGE_FEATURE_PERM = 'platform_core.change_featureflag'


class _Base(APIView):
    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = "personnel : action de back-office hors contexte, droit Django exigé par le service"


class StepUpStatusView(_Base):
    """`GET` : état de la fenêtre. `{active, valid_until, validity_minutes}`."""

    def get(self, request):
        if not step_up.is_backoffice_staff(request.user):
            self.permission_denied(request, message="Action réservée au personnel du back-office.")
        until = step_up.get_valid_until(request.user)
        return Response({'active': until is not None, 'valid_until': until, 'validity_minutes': step_up.step_up_minutes()})


class StepUpRequestView(_Base):
    """`POST` : envoie le code. 204."""

    def post(self, request):
        step_up.request_step_up(request.user)
        return Response(status=204)


class StepUpConfirmView(_Base):
    """`POST {code}` : ouvre la fenêtre. `{active, valid_until}`."""

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        until = step_up.confirm_step_up(request.user, data.get('code'))
        return Response({'active': True, 'valid_until': until})


class _FeatureBase(_Base):
    def check_staff(self, request):
        if not (request.user.is_active and request.user.has_perm(CHANGE_FEATURE_PERM)):
            raise PermissionDenied("Vous n'avez pas le droit de gérer les fonctionnalités.")


class FeatureListView(_FeatureBase):
    """`GET features/` : `{results: [{key, label, enabled}]}`."""

    def get(self, request):
        self.check_staff(request)
        return Response({'results': features.get_all()})


class FeatureDetailView(_FeatureBase):
    """`PATCH features/<key>/ {enabled: bool}` : droit + seconde authentification ; journalisé (ancienne et nouvelle valeur)."""

    def patch(self, request, key):
        self.check_staff(request)
        step_up.ensure_step_up(request.user)
        data = request.data if isinstance(request.data, dict) else {}

        def audit(flag, old):
            record_audit(request.user, 'FEATURE_SWITCH_CHANGED', target=flag,
                         details=f"{flag.key} : enabled {old!r} -> {flag.enabled!r}")

        return Response(features.set_enabled(key, data.get('enabled'), on_change=audit))

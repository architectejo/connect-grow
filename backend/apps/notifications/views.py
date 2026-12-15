from django.conf import settings
from django.db import IntegrityError
from django.http import HttpResponse
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.pagination import OptionalPagination

from . import digest, services
from .models import DigestSetting, Notification, NotificationPreference, PushSubscription
from .serializers import NotificationSerializer, PushSubscriptionSerializer


class NotificationViewSet(viewsets.ModelViewSet):
    """Notifications de l'utilisateur connecté : lecture, marquage « lu », suppression.
    La création est réservée au système (`services.notify`)."""

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    # Notifications du compte, tous contextes confondus (ADR 0006, 9.8) : l'en-tête X-Context est ignoré.
    acting_context_exempt = "toujours personnel : les notifications appartiennent au compte (ADR 0006, 9.8)"
    pagination_class = OptionalPagination
    http_method_names = ['get', 'patch', 'delete', 'post', 'head', 'options']

    def get_queryset(self):
        return services.visible_notifications(self.request.user.id).order_by('-created_at')

    def create(self, request, *args, **kwargs):
        return Response(
            {"error": "Les notifications sont créées par le système."}, status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=False, methods=['post'])
    def mark_all_as_read(self, request):
        services.mark_all_read(request.user.id)
        return Response({'status': 'notifications marked as read'})


class PushSubscriptionView(APIView):
    """GET : mes abonnements ; POST : s'abonner (idempotent sur `endpoint`) ; DELETE : se désabonner."""

    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = "abonnement du navigateur du compte, indépendant du contexte"

    def get(self, request):
        rows = PushSubscription.objects.filter(user=request.user)
        return Response(PushSubscriptionSerializer(rows, many=True).data)

    def post(self, request):
        serializer = PushSubscriptionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        agent = request.META.get('HTTP_USER_AGENT', '')[:255]
        taken = Response({'error': "Cet appareil est déjà associé à un autre compte."}, status=status.HTTP_409_CONFLICT)
        existing = PushSubscription.objects.filter(endpoint=data['endpoint']).first()
        if existing is not None and existing.user_id != request.user.pk:
            return taken  # jamais de réaffectation d'un endpoint à un autre compte
        try:
            row, created = PushSubscription.objects.update_or_create(
                endpoint=data['endpoint'], user=request.user,
                defaults={'p256dh': data['p256dh'], 'auth': data['auth'], 'user_agent': agent},
            )
        except IntegrityError:  # abonnement simultané du même endpoint par un autre compte
            return taken
        return Response(PushSubscriptionSerializer(row).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    def delete(self, request):
        endpoint = request.data.get('endpoint') if hasattr(request.data, 'get') else None
        if not endpoint:
            return Response({'error': "Le champ endpoint est obligatoire."}, status=status.HTTP_400_BAD_REQUEST)
        PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PushSubscriptionDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = "abonnement du navigateur du compte, indépendant du contexte"

    def delete(self, request, pk):
        PushSubscription.objects.filter(user=request.user, pk=pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class VapidPublicKeyView(APIView):
    """Clé publique VAPID (publique par nature) ; vide si le Web Push n'est pas configuré."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    acting_context_exempt = "donnée publique de configuration"

    def get(self, request):
        key = settings.VAPID_PUBLIC_KEY
        return Response({'public_key': key, 'enabled': bool(key)})


class PreferenceSerializer(serializers.Serializer):
    notification_type = serializers.ChoiceField(choices=Notification.NotificationType.choices)
    push_enabled = serializers.BooleanField(required=False)
    mail_enabled = serializers.BooleanField(required=False)


class NotificationPreferencesView(APIView):
    """GET : réglages par type + résumé quotidien ; PATCH : `{preferences: [...], digest_enabled}` (partiel)."""

    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = "réglages du compte"

    def _state(self, user):
        stored = {p.notification_type: p for p in NotificationPreference.objects.filter(user=user)}
        prefs = [{'notification_type': value, 'push_enabled': stored[value].push_enabled if value in stored else True,
                  'mail_enabled': stored[value].email_enabled if value in stored else True}
                 for value, _label in Notification.NotificationType.choices]
        return {'preferences': prefs, 'digest_enabled': digest.digest_enabled(user.id)}

    def get(self, request):
        return Response(self._state(request.user))

    def patch(self, request):
        body = request.data
        if not hasattr(body, 'get'):
            return Response({'error': "Le corps de la requête doit être un objet."}, status=status.HTTP_400_BAD_REQUEST)
        preferences = body.get('preferences')
        if preferences is None:
            preferences = []
        if not isinstance(preferences, list):
            return Response({'preferences': ["Une liste de réglages est attendue."]}, status=status.HTTP_400_BAD_REQUEST)
        serializer = PreferenceSerializer(data=preferences, many=True)
        serializer.is_valid(raise_exception=True)
        for item in serializer.validated_data:
            values = {k: item[k] for k in ('push_enabled',) if k in item}
            if 'mail_enabled' in item:
                values['email_enabled'] = item['mail_enabled']
            NotificationPreference.objects.update_or_create(
                user=request.user, notification_type=item['notification_type'], defaults=values)
        if 'digest_enabled' in request.data:
            DigestSetting.objects.update_or_create(
                user=request.user, defaults={'digest_enabled': bool(request.data['digest_enabled'])})
        return Response(self._state(request.user))


class DigestUnsubscribeView(APIView):
    """Désabonnement du résumé quotidien en un clic, par jeton signé (GET depuis le lien du courriel, POST pour
    List-Unsubscribe-Post). Idempotent ; sans authentification."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    acting_context_exempt = "jeton signé, sans session"

    def _unsubscribe(self, request):
        user_id = digest.read_unsubscribe_token(request.query_params.get('token', ''))
        if user_id is None:
            return None
        DigestSetting.objects.update_or_create(user_id=user_id, defaults={'digest_enabled': False})
        return user_id

    def get(self, request):
        if self._unsubscribe(request) is None:
            return HttpResponse("Lien de désabonnement invalide.", status=400, content_type='text/plain; charset=utf-8')
        return HttpResponse(
            "<!doctype html><meta charset='utf-8'><title>Désabonnement</title>"
            "<p>Vous ne recevrez plus le résumé quotidien de Connecte+. "
            "Vous pouvez le réactiver dans les paramètres de notification.</p>",
            content_type='text/html; charset=utf-8')

    def post(self, request):
        if self._unsubscribe(request) is None:
            return Response({'error': "Lien de désabonnement invalide."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'digest_enabled': False})

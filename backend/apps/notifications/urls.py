"""Routes montées sous `api/v1/interactions/` : URL historiques conservées."""
from django.urls import include, path
from rest_framework.routers import SimpleRouter

from . import views
from .views import NotificationViewSet

router = SimpleRouter()
router.register(r'notifications', NotificationViewSet, basename='notification')

urlpatterns = [
    path('push/vapid-key/', views.VapidPublicKeyView.as_view()),
    path('push/devices/', views.PushSubscriptionView.as_view()),
    path('push/devices/<uuid:pk>/', views.PushSubscriptionDetailView.as_view()),
    path('notification-preferences/', views.NotificationPreferencesView.as_view()),
    path('digest/unsubscribe/', views.DigestUnsubscribeView.as_view()),
    path('', include(router.urls)),
]

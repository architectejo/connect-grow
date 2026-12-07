"""Routes de `/api/v1/stats/` : graphiques de visibilité et export CSV (L1-14)."""
from django.urls import path

from . import views

urlpatterns = [
    path('context/', views.ContextStatsView.as_view(), name='stats_context'),
    path('context/export/', views.ContextStatsExportView.as_view(), name='stats_context_export'),
    path('offers/<uuid:pk>/', views.OfferVisibilityStatsView.as_view(), name='stats_offer'),
    path('offers/<uuid:pk>/export/', views.OfferStatsExportView.as_view(), name='stats_offer_export'),
    path('promotions/<uuid:pk>/', views.PromotionStatsView.as_view(), name='stats_promotion'),
    path('promotions/<uuid:pk>/export/', views.PromotionStatsExportView.as_view(), name='stats_promotion_export'),
]

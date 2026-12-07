from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .stats_views import DashboardStatsView, OfferStatsView, PublicSellerProfileView
from .views_share import OfferShareMetaView, SellerShareMetaView
from .views import FavoriteViewSet, OfferViewSet

router = DefaultRouter()
router.register(r'posts', OfferViewSet, basename='offer')
router.register(r'favorites', FavoriteViewSet, basename='favorite')

urlpatterns = [
    path('stats/dashboard/', DashboardStatsView.as_view(), name='dashboard_stats'),
    path('stats/post/<uuid:pk>/', OfferStatsView.as_view(), name='offer_stats'),
    path('sellers/<str:context_type>/<str:context_id>/', PublicSellerProfileView.as_view(), name='seller_profile'),
    path('sellers/<str:context_type>/<str:context_id>/share-meta/', SellerShareMetaView.as_view(), name='seller_share_meta'),
    path('posts/<uuid:pk>/share-meta/', OfferShareMetaView.as_view(), name='offer_share_meta'),
    path('', include(router.urls)),
]

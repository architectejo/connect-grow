"""Routes de `/api/v1/share/` : aperçus Open Graph (contrat : docs/specs/L1-12-OG-contrat-api.md)."""
from django.urls import path

from . import share_views

urlpatterns = [
    path('seller/<str:ctype>/<str:cid>/', share_views.ShareSellerView.as_view(), name='share-seller'),
    path('<str:kind>/<str:ident>/', share_views.ShareView.as_view(), name='share'),
]

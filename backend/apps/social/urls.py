"""Routes de `/api/v1/social/` (contrat : docs/specs/L2-10-contrat-api.md)."""
from django.urls import path

from . import views

ORG = 'organizations/<uuid:org_id>/'

urlpatterns = [
    path(ORG + 'connection/', views.ConnectionView.as_view(), name='social-connection'),
    path(ORG + 'posts/', views.PostListView.as_view(), name='social-posts'),
    path(ORG + 'posts/<uuid:post_id>/retry/', views.PostRetryView.as_view(), name='social-post-retry'),
]

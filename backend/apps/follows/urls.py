from django.urls import path

from .views import (
    FollowListView, FollowTargetView, OrganizationPageView, OrganizationPostDetailView, OrganizationPostsViewSet,
)

urlpatterns = [
    path('pages/organizations/<uuid:pk>/', OrganizationPageView.as_view(), name='organization_page'),
    path(
        'pages/organizations/<uuid:pk>/posts/', OrganizationPostsViewSet.as_view({'get': 'list', 'post': 'create'}),
        name='organization_posts',
    ),
    path(
        'pages/organizations/<uuid:pk>/posts/<uuid:post_id>/', OrganizationPostDetailView.as_view(),
        name='organization_post_detail',
    ),
    path('follows/', FollowListView.as_view(), name='follow_list'),
    path('follows/<str:path_type>/<str:context_id>/', FollowTargetView.as_view(), name='follow_target'),
]

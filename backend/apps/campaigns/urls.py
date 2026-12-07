"""Routes de `/api/v1/campaigns/` (contrat : docs/specs/DEMO-H-contrat-api.md)."""
from django.urls import path

from . import views

urlpatterns = [
    path('', views.CampaignListView.as_view(), name='campaigns-list'),
    path('donations/', views.DonationListView.as_view(), name='campaigns-donations'),
    path('donations/<uuid:pk>/', views.DonationDetailView.as_view(), name='campaigns-donation-detail'),
    path('manage/', views.ManageListCreateView.as_view(), name='campaigns-manage'),
    path('manage/<uuid:pk>/', views.ManageDetailView.as_view(), name='campaigns-manage-detail'),
    path('manage/<uuid:pk>/publish/', views.PublishView.as_view(), name='campaigns-publish'),
    path('manage/<uuid:pk>/close/', views.CloseView.as_view(), name='campaigns-close'),
    path('manage/<uuid:pk>/donations/', views.ManageDonationsView.as_view(), name='campaigns-manage-donations'),
    path('staff/', views.StaffListView.as_view(), name='campaigns-staff'),
    path('staff/<uuid:pk>/suspend/', views.StaffSuspendView.as_view(), name='campaigns-staff-suspend'),
    path('staff/<uuid:pk>/reinstate/', views.StaffReinstateView.as_view(), name='campaigns-staff-reinstate'),
    path('staff/<uuid:pk>/close/', views.StaffCloseView.as_view(), name='campaigns-staff-close'),
    path('<uuid:pk>/', views.CampaignDetailView.as_view(), name='campaigns-detail'),
    path('<uuid:pk>/donations/', views.DonationCreateView.as_view(), name='campaigns-donate'),
]

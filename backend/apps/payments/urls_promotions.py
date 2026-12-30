"""Routes de `/api/v1/promotions/` : formules, achat, état, emplacements sponsorisés, modération."""
from django.urls import path

from . import views_promotions as views

urlpatterns = [
    path('packages/', views.PackageListView.as_view(), name='promotions-packages'),
    path('sponsored/', views.SponsoredView.as_view(), name='promotions-sponsored'),
    path('sponsored/events/', views.SponsoredEventView.as_view(), name='promotions-sponsored-events'),
    path('targets/<str:kind>/<uuid:pk>/', views.TargetView.as_view(), name='promotions-target'),
    path('staff/', views.StaffPromotionListView.as_view(), name='promotions-staff-list'),
    path('staff/<uuid:pk>/suspend/', views.StaffPromotionSuspendView.as_view(), name='promotions-staff-suspend'),
    path('staff/<uuid:pk>/reinstate/', views.StaffPromotionReinstateView.as_view(), name='promotions-staff-reinstate'),
    path('', views.PromotionListCreateView.as_view(), name='promotions-list'),
    path('<uuid:pk>/', views.PromotionDetailView.as_view(), name='promotions-detail'),
]

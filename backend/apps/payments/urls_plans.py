"""Routes de `/api/v1/entitlements/` : plans, droits, achats."""
from django.urls import path

from . import views_plans as views

urlpatterns = [
    path('plans/', views.PlanListView.as_view(), name='entitlements-plans'),
    path('summary/', views.SummaryView.as_view(), name='entitlements-summary'),
    path('rights/', views.RightsView.as_view(), name='entitlements-rights'),
    path('purchases/', views.PurchaseListCreateView.as_view(), name='entitlements-purchases'),
    path('purchases/<uuid:pk>/', views.PurchaseDetailView.as_view(), name='entitlements-purchase-detail'),
    path('purchases/<uuid:pk>/cancel/', views.PurchaseCancelView.as_view(), name='entitlements-purchase-cancel'),
]

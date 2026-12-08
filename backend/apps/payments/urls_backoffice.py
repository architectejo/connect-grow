from django.urls import path

from . import views_backoffice as views

urlpatterns = [
    path('finance/dashboard/', views.FinanceDashboardView.as_view(), name='backoffice-finance-dashboard'),
    path('finance/export/', views.FinanceExportView.as_view(), name='backoffice-finance-export'),
]

"""Routes de `/api/v1/payments/` : lecture, webhook signé, personnel. Aucune route ne change un statut de paiement."""
from django.urls import path

from . import views

urlpatterns = [
    path('webhooks/<str:provider>/', views.WebhookView.as_view(), name='payments-webhook'),
    path('payments/', views.PaymentListView.as_view(), name='payments-list'),
    path('payments/<uuid:pk>/', views.PaymentDetailView.as_view(), name='payments-detail'),
    path('staff/refunds/', views.StaffRefundCreateView.as_view(), name='payments-staff-refund-create'),
    path('staff/refunds/<uuid:pk>/approve/', views.StaffRefundDecisionView.as_view(decision='approve'),
         name='payments-staff-refund-approve'),
    path('staff/refunds/<uuid:pk>/reject/', views.StaffRefundDecisionView.as_view(decision='reject'),
         name='payments-staff-refund-reject'),
    path('staff/cases/', views.StaffCaseListView.as_view(), name='payments-staff-cases'),
    path('staff/cases/<uuid:pk>/resolve/', views.StaffCaseResolveView.as_view(), name='payments-staff-case-resolve'),
]

from django.urls import path

from . import views_backoffice as views

urlpatterns = [
    path('step-up/', views.StepUpStatusView.as_view(), name='backoffice-step-up'),
    path('step-up/request/', views.StepUpRequestView.as_view(), name='backoffice-step-up-request'),
    path('step-up/confirm/', views.StepUpConfirmView.as_view(), name='backoffice-step-up-confirm'),
    path('features/', views.FeatureListView.as_view(), name='backoffice-features'),
    path('features/<str:key>/', views.FeatureDetailView.as_view(), name='backoffice-feature-detail'),
]

"""Routes de `/api/v1/subscriptions/` (contrat : docs/specs/DEMO-H-contrat-api.md)."""
from django.urls import path

from . import views

urlpatterns = [
    path('plans/', views.PlanListView.as_view(), name='subscriptions-plans'),
    path('plans/<uuid:pk>/', views.PlanDetailView.as_view(), name='subscriptions-plan-detail'),
    path('plans/<uuid:pk>/subscribe/', views.SubscribeView.as_view(), name='subscriptions-subscribe'),
    path('mine/', views.MineListView.as_view(), name='subscriptions-mine'),
    path('mine/<uuid:pk>/', views.MineDetailView.as_view(), name='subscriptions-mine-detail'),
    path('mine/<uuid:pk>/renew/', views.RenewView.as_view(), name='subscriptions-renew'),
    path('mine/<uuid:pk>/cancel/', views.CancelView.as_view(), name='subscriptions-cancel'),
    path('manage/plans/', views.ManagePlanListCreateView.as_view(), name='subscriptions-manage-plans'),
    path('manage/plans/<uuid:pk>/', views.ManagePlanDetailView.as_view(), name='subscriptions-manage-plan-detail'),
    path('manage/plans/<uuid:pk>/subscribers/', views.ManageSubscribersView.as_view(),
          name='subscriptions-manage-subscribers'),
]

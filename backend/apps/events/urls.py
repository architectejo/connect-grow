"""Routes de `/api/v1/events/` (contrat : docs/specs/DEMO-D-contrat-api.md)."""
from django.urls import path

from . import views

urlpatterns = [
    path('', views.EventListView.as_view(), name='events-list'),
    path('calendar/', views.CalendarView.as_view(), name='events-calendar'),
    path('categories/', views.CategoryListView.as_view(), name='events-categories'),
    path('orders/', views.OrderListView.as_view(), name='events-orders'),
    path('orders/<uuid:pk>/', views.OrderDetailView.as_view(), name='events-order-detail'),
    path('orders/<uuid:pk>/pdf/', views.OrderPdfView.as_view(), name='events-order-pdf'),
    path('tickets/', views.TicketListView.as_view(), name='events-tickets'),
    path('tickets/<uuid:pk>/', views.TicketDetailView.as_view(), name='events-ticket-detail'),
    path('tickets/<uuid:pk>/pdf/', views.TicketPdfView.as_view(), name='events-ticket-pdf'),
    path('my-check-ins/', views.MyCheckInListView.as_view(), name='events-my-check-ins'),
    path('manage/', views.ManageListCreateView.as_view(), name='events-manage'),
    path('manage/trash/', views.TrashListView.as_view(), name='events-trash-list'),
    path('manage/<uuid:pk>/', views.ManageDetailView.as_view(), name='events-manage-detail'),
    path('manage/<uuid:pk>/publish/', views.PublishView.as_view(), name='events-publish'),
    path('manage/<uuid:pk>/postpone/', views.PostponeView.as_view(), name='events-postpone'),
    path('manage/<uuid:pk>/cancel/', views.CancelView.as_view(), name='events-cancel'),
    path('manage/<uuid:pk>/trash/', views.TrashView.as_view(), name='events-trash'),
    path('manage/<uuid:pk>/restore/', views.RestoreView.as_view(), name='events-restore'),
    path('manage/<uuid:pk>/delete/', views.DeleteView.as_view(), name='events-delete'),
    path('manage/<uuid:pk>/ticket-types/', views.TicketTypeCreateView.as_view(), name='events-ticket-types'),
    path('manage/<uuid:pk>/ticket-types/<uuid:type_id>/', views.TicketTypeUpdateView.as_view(),
         name='events-ticket-type-detail'),
    path('manage/<uuid:pk>/staff/', views.StaffListView.as_view(), name='events-staff'),
    path('manage/<uuid:pk>/staff/<uuid:assignment_id>/', views.StaffDetailView.as_view(), name='events-staff-detail'),
    path('manage/<uuid:pk>/check-in/', views.CheckInView.as_view(), name='events-check-in'),
    path('manage/<uuid:pk>/verify/', views.VerifyTicketView.as_view(), name='events-verify-ticket'),
    path('manage/<uuid:pk>/summary/', views.SummaryView.as_view(), name='events-summary'),
    path('<uuid:pk>/', views.EventDetailView.as_view(), name='events-detail'),
    path('<uuid:pk>/ics/', views.EventCalendarFileView.as_view(), name='events-ics'),
    path('<uuid:pk>/orders/', views.OrderCreateView.as_view(), name='events-order-create'),
]

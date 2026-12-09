"""Routes de `/api/v1/support/` (contrat : docs/specs/L1-21-contrat-api.md)."""
from django.urls import path

from . import views

T = 'tickets/<uuid:ticket_id>/'

urlpatterns = [
    path('config/', views.ConfigView.as_view(), name='support-config'),
    path('help/categories/', views.HelpCategoryListView.as_view(), name='support-help-categories'),
    path('help/articles/', views.HelpArticleListView.as_view(), name='support-help-articles'),
    path('help/articles/<slug:slug>/', views.HelpArticleDetailView.as_view(), name='support-help-article'),
    path('tickets/', views.TicketCreateView.as_view(), name='support-tickets'),
    path('tickets/mine/', views.TicketListView.as_view(), name='support-tickets-mine'),
    path('tickets/guest/<uuid:ticket_id>/', views.GuestTicketView.as_view(), name='support-guest-ticket'),
    path('tickets/guest/<uuid:ticket_id>/messages/', views.GuestMessageView.as_view(), name='support-guest-messages'),
    path(T, views.TicketDetailView.as_view(), name='support-ticket'),
    path(T + 'messages/', views.TicketMessageView.as_view(), name='support-ticket-messages'),
    path(T + 'close/', views.TicketCloseView.as_view(), name='support-ticket-close'),
    path('staff/tickets/', views.StaffTicketListView.as_view(), name='support-staff-tickets'),
    path('staff/tickets/<uuid:ticket_id>/', views.StaffTicketDetailView.as_view(), name='support-staff-ticket'),
    path('staff/tickets/<uuid:ticket_id>/messages/', views.StaffReplyView.as_view(), name='support-staff-reply'),
    path('staff/tickets/<uuid:ticket_id>/status/', views.StaffStatusView.as_view(), name='support-staff-status'),
]

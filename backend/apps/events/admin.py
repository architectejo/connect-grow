"""Back-office : réglages de la billetterie (journalisés) ; événements, commandes et billets en consultation."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import Event, EventsSettings, Ticket, TicketOrder, TicketType


class _ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EventsSettings)
class EventsSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    pass


@admin.register(Event)
class EventAdmin(_ReadOnly):
    list_display = ('title', 'status', 'starts_at', 'organizer_context_type')
    list_filter = ('status',)
    search_fields = ('title',)


@admin.register(TicketType)
class TicketTypeAdmin(_ReadOnly):
    list_display = ('name', 'event', 'price', 'currency', 'quota', 'is_active')


@admin.register(TicketOrder)
class TicketOrderAdmin(_ReadOnly):
    list_display = ('created_at', 'event', 'quantity', 'total_amount', 'currency', 'status', 'refund_requested_at')
    list_filter = ('status',)
    exclude = ('buyer_id', 'idempotency_key')


@admin.register(Ticket)
class TicketAdmin(_ReadOnly):
    list_display = ('code', 'event', 'status', 'checked_in_at')
    list_filter = ('status',)
    exclude = ('holder_id', 'checked_in_by_id')

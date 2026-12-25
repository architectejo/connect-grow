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
    # Lecture seule : ce champ contournerait l'interrupteur `ticketing` de `platform_core`, qui coupe déjà les commandes et
    # exige une seconde authentification. Aide définie ici et non dans le modèle : pas de migration.
    readonly_fields = ('ticketing_enabled',)

    def get_form(self, request, obj=None, change=False, **kwargs):
        kwargs['help_texts'] = {'ticketing_enabled': (
            "Lecture seule. Pour ouvrir ou couper la billetterie, utilisez l'interrupteur « Billetterie » dans "
            "l'administration de Connecte+, page « Fonctionnalités ».")}
        return super().get_form(request, obj, change, **kwargs)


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

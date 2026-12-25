"""Back-office : réglages de la billetterie et catégories (journalisés) ; événements, commandes et billets en
consultation."""
from django.contrib import admin
from django.db import transaction

from apps.common.admin_mixins import SingletonSettingsAdminMixin
from apps.moderation.services import record_audit

from .models import Event, EventCategory, EventsSettings, Ticket, TicketOrder, TicketType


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


@admin.register(EventCategory)
class EventCategoryAdmin(admin.ModelAdmin):
    """Une catégorie utilisée ne se supprime pas (`PROTECT`) : on la désactive."""

    list_display = ('name', 'slug', 'position', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name',)

    def get_readonly_fields(self, request, obj=None):
        return ('slug',) if obj else ()  # clé du semis et des liens partagés

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change:
            record_audit(request.user, 'EVENT_CATEGORY_CREATED', target=obj, details=f'{obj.name} ({obj.slug})')
            return
        changes = [f'{name} : {form.initial.get(name)!r} -> {getattr(obj, name)!r}' for name in form.changed_data
                   if form.initial.get(name) != getattr(obj, name)]
        if changes:
            record_audit(request.user, 'EVENT_CATEGORY_UPDATED', target=obj, details='; '.join(changes))

    def delete_model(self, request, obj):
        record_audit(request.user, 'EVENT_CATEGORY_DELETED', target=obj, details=f'{obj.name} ({obj.slug})')
        super().delete_model(request, obj)

    @transaction.atomic  # suppression refusée par `PROTECT` : aucune ligne d'audit ne reste
    def delete_queryset(self, request, queryset):
        for obj in queryset:
            record_audit(request.user, 'EVENT_CATEGORY_DELETED', target=obj, details=f'{obj.name} ({obj.slug})')
        super().delete_queryset(request, queryset)


@admin.register(Event)
class EventAdmin(_ReadOnly):
    list_display = ('title', 'status', 'deleted_at', 'category', 'starts_at', 'organizer_context_type')
    list_filter = ('status', 'category')
    list_select_related = ('category',)  # l'admin ne joint pas de lui-même une clé étrangère qui accepte le nul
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

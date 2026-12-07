"""Back-office : réglages des abonnements (journalisés) ; formules, abonnements et périodes en consultation."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import Subscription, SubscriptionCharge, SubscriptionPlan, SubscriptionsSettings


class _ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionsSettings)
class SubscriptionsSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    pass


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(_ReadOnly):
    list_display = ('name', 'owner_context_type', 'price', 'currency', 'period', 'is_active')
    list_filter = ('is_active', 'period')
    search_fields = ('name',)


@admin.register(Subscription)
class SubscriptionAdmin(_ReadOnly):
    list_display = ('created_at', 'plan', 'status', 'current_period_end')
    list_filter = ('status',)
    exclude = ('subscriber_id',)


@admin.register(SubscriptionCharge)
class SubscriptionChargeAdmin(_ReadOnly):
    list_display = ('created_at', 'subscription', 'sequence', 'amount', 'currency', 'status')
    list_filter = ('status',)
    exclude = ('subscriber_id', 'idempotency_key')

"""Back-office : réglages des dons (journalisés) ; campagnes et dons en consultation (aucune édition manuelle)."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import Campaign, CampaignsSettings, Donation


class _ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CampaignsSettings)
class CampaignsSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        # Couper ou rouvrir les dons reste réservé au super-administrateur ; le rôle Administrateur règle les montants.
        return () if request.user.is_superuser else ('donations_enabled',)


@admin.register(Campaign)
class CampaignAdmin(_ReadOnly):
    list_display = ('title', 'status', 'goal_amount', 'currency', 'ends_at')
    list_filter = ('status',)
    search_fields = ('title',)


@admin.register(Donation)
class DonationAdmin(_ReadOnly):
    list_display = ('created_at', 'campaign', 'amount', 'currency', 'status', 'is_anonymous')
    list_filter = ('status',)
    exclude = ('donor_id', 'idempotency_key', 'message')  # données personnelles : pas dans le back-office courant

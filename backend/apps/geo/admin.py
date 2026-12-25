from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import GeoSettings


@admin.register(GeoSettings)
class GeoSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    """Réglages géographiques (règle 11) : ligne unique, création et modifications journalisées (règle 12)."""

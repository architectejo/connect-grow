"""Back-office : réglages modifiables ; connexions et publications en lecture seule (jamais le jeton)."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import SocialConnection, SocialPost, SocialSettings


@admin.register(SocialSettings)
class SocialSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    pass


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SocialConnection)
class SocialConnectionAdmin(ReadOnlyAdmin):
    list_display = ('page_name', 'status', 'organization_id', 'connected_at')
    exclude = ('token_encrypted',)


@admin.register(SocialPost)
class SocialPostAdmin(ReadOnlyAdmin):
    list_display = ('content_type', 'status', 'attempts', 'organization_id', 'created_at')
    list_filter = ('status', 'content_type')

from django.contrib import admin

from apps.common.image_uploads import UploadedImageAdminMixin
from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import Follow, FollowSettings, Post


@admin.register(FollowSettings)
class FollowSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    """Réglages du suivi (règle 11) : ligne unique, création et modifications journalisées (règle 12)."""


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display = ('context_type', 'context_id', 'notify_posts', 'created_at')
    list_filter = ('context_type',)
    exclude = ('user_id',)  # aucune identité de compte dans l'administration (minimisation)


@admin.register(Post)
class PostAdmin(UploadedImageAdminMixin, admin.ModelAdmin):
    list_display = ('context_id', 'created_at')
    search_fields = ('body',)

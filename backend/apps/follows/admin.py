from django.contrib import admin

from apps.common.image_uploads import UploadedImageAdminMixin

from .models import Follow, FollowSettings, Post


@admin.register(FollowSettings)
class FollowSettingsAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not FollowSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display = ('context_type', 'context_id', 'notify_posts', 'created_at')
    list_filter = ('context_type',)
    exclude = ('user_id',)  # aucune identité de compte dans l'administration (minimisation)


@admin.register(Post)
class PostAdmin(UploadedImageAdminMixin, admin.ModelAdmin):
    list_display = ('context_id', 'created_at')
    search_fields = ('body',)

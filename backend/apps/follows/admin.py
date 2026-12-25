from django.contrib import admin

from apps.common.image_uploads import delete_image_after_commit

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
class PostAdmin(admin.ModelAdmin):
    list_display = ('context_id', 'created_at')
    search_fields = ('body',)

    def save_model(self, request, obj, form, change):
        if change and 'image' in form.changed_data:
            delete_image_after_commit(form.initial.get('image'), f"la publication {obj.pk}")
        super().save_model(request, obj, form, change)

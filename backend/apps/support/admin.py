"""Back-office : articles et catégories modifiables ; demandes en lecture (les réponses passent par l'API, journalisées)."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import HelpArticle, HelpCategory, SupportMessage, SupportSettings, SupportTicket


@admin.register(SupportSettings)
class SupportSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    pass


@admin.register(HelpCategory)
class HelpCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'position', 'is_active')
    prepopulated_fields = {'slug': ('name',)}


@admin.register(HelpArticle)
class HelpArticleAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'is_faq', 'is_published', 'position')
    list_filter = ('category', 'is_published', 'is_faq')
    search_fields = ('title', 'summary', 'body')
    prepopulated_fields = {'slug': ('title',)}


class MessageInline(admin.TabularInline):
    model = SupportMessage
    extra = 0
    can_delete = False
    readonly_fields = ('author_id', 'is_staff', 'body', 'created_at')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    list_display = ('reference', 'subject', 'category', 'status', 'last_activity_at')
    list_filter = ('status', 'category')
    search_fields = ('reference', 'subject')
    inlines = [MessageInline]
    exclude = ('guest_token_hash',)

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields if f.name != 'guest_token_hash']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

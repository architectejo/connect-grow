"""Back-office : réglages modifiables ; offres et candidatures en lecture seule, sans CV ni identité du candidat."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import JobApplication, JobOffer, JobSettings


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(JobSettings)
class JobSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        # L'ouverture des questions de présélection attend une validation juridique (ECA-09-Q) : super-administrateur seul.
        return () if request.user.is_superuser else ('screening_questions_enabled',)


@admin.register(JobOffer)
class JobOfferAdmin(ReadOnlyAdmin):
    list_display = ('title', 'contract_type', 'status', 'deadline', 'organization_id')
    list_filter = ('status', 'contract_type')
    search_fields = ('title',)


@admin.register(JobApplication)
class JobApplicationAdmin(ReadOnlyAdmin):
    list_display = ('id', 'offer', 'status', 'applied_at')
    list_filter = ('status',)
    fields = ('offer', 'status', 'applied_at', 'status_changed_at', 'consent_at', 'consent_version')

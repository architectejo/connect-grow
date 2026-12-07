"""Back-office : réglages modifiables ; appels d'offres en LECTURE SEULE (la date limite ne se modifie pas ici).

Les soumissions ne sont volontairement PAS enregistrées : leur contenu reste scellé, administration comprise. Seul
leur nombre est affiché.
"""
from django.contrib import admin
from django.db.models import Count

from apps.common.admin_mixins import SingletonSettingsAdminMixin

from .models import Tender, TenderSettings


@admin.register(TenderSettings)
class TenderSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    pass


@admin.register(Tender)
class TenderAdmin(admin.ModelAdmin):
    list_display = ('reference', 'title', 'status', 'closes_at', 'opened_at', 'submissions_count')
    list_filter = ('status',)
    search_fields = ('reference', 'title')
    exclude = ('awarded_submission_id',)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_submissions=Count('submissions'))

    @admin.display(description="Soumissions")
    def submissions_count(self, obj):
        return obj._submissions

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

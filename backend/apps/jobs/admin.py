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
    # Super-administrateur seul : l'ouverture des questions de présélection et les termes refusés attendent une validation
    # juridique (ECA-09-Q) ; le texte de consentement et sa version vont ensemble (preuve gardée par candidature).
    RESERVED = ('screening_questions_enabled', 'screening_forbidden_terms', 'consent_version', 'consent_text')
    LABELS = {
        'cv_max_mb': "Taille maximale d'un CV (Mo)",
        'message_max_length': "Longueur maximale du message d'une candidature",
        'description_max_length': "Longueur maximale de la description d'une offre",
        'max_applications_per_day': "Candidatures par compte sur 24 heures",
        'max_open_offers_per_organization': "Offres ouvertes par organisation",
        'consent_version': "Version du texte de consentement",
        'consent_text': "Texte de consentement",
        'screening_questions_enabled': "Questions de présélection ouvertes",
        'screening_max_questions': "Questions par offre",
        'screening_question_max_length': "Longueur maximale d'une question",
        'screening_max_options': "Choix par question",
        'screening_option_max_length': "Longueur maximale d'un choix",
        'screening_answer_max_length': "Longueur maximale d'une réponse libre",
        'screening_forbidden_terms': "Termes refusés dans une question",
        'screening_guidance_text': "Rappel affiché à l'organisation",
    }

    def get_readonly_fields(self, request, obj=None):
        return () if request.user.is_superuser else self.RESERVED

    def get_form(self, request, obj=None, change=False, **kwargs):
        return super().get_form(request, obj, change, **{**kwargs, 'labels': self.LABELS})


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

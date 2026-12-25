"""Back-office Django de `identity`.

Principes (règles 2, 3, 10, 12) :
- aucune élévation de privilège par l'admin : `is_superuser`, `is_staff`, groupes et
  permissions directes ne sont modifiables que par un super-administrateur, et le mot de
  passe (empreinte) ne l'est jamais ici ;
- la vérification (`is_verified`) et les décisions KYC ne se saisissent pas à la main :
  elles ne naissent que de `decide_kyc_document` (journalisée) ;
- les pièces d'identité ne sont ni affichées ni téléchargeables depuis l'admin.
"""
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect
from django.db.models import Q
from django.template.response import TemplateResponse
from rest_framework import serializers

from apps.common.admin_mixins import SingletonSettingsAdminMixin
from apps.common.contexts import CONTEXT_ORGANIZATION, ContextDenied
from apps.common.image_uploads import UploadedImageAdminMixin, delete_image_after_commit
from apps.common.singletons import is_orphan_row
from apps.moderation.services import record_audit

from . import capabilities, services
from .permissions import REVIEW_KYC_PERMISSION
from .models import (
    ContactConsent, KycDecision, LegalAcceptance, HighAssuranceCategory, IdentitySettings, KycDocument, Membership, OtpCode,
    Organization, OrganizationCreationReview, OrganizationNameChangeRequest, OrganizationNameHistory, OrganizationRestorationRequest, OrganizationRestriction, RestrictionCategory, OrganizationDocumentRequirement, OrganizationInvitation,
    PrimaryAdminNomination, ProviderProfile, User,
)


class AccountConflict(Exception):
    """Le compte affiché n'est plus celui de la base : rien n'est enregistré."""

    def __init__(self, message, deleted=False):
        super().__init__(message)
        self.deleted = deleted


class RightsSeenField(forms.CharField):
    """Champ technique : jamais compté parmi les champs modifiés."""

    widget = forms.HiddenInput

    def has_changed(self, initial, data):
        return False


class UserAdminForm(forms.ModelForm):
    # Droits du compte à l'affichage : les cases d'une page affichée avant un retrait de droits les rendraient.
    rights_seen = RightsSeenField(required=False, label='')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['rights_seen'] = services.rights_fingerprint(self.instance)

    def shows_rights_of(self, current):
        """Le formulaire part-il des droits actuels du compte ? Envoyé sans `rights_seen`, on ignore ce que la page montrait :
        il ne peut changer aucun droit, et ceux lus au début de la requête servent de référence."""
        seen = self.cleaned_data.get('rights_seen')
        if not seen:
            if not {'is_active', *UserAdmin.SUPERUSER_ONLY}.isdisjoint(self.changed_data):
                return False
            seen = self.initial['rights_seen']
        return seen == services.rights_fingerprint(current)


@admin.register(User)
class UserAdmin(UploadedImageAdminMixin, admin.ModelAdmin):
    form = UserAdminForm
    uploaded_image = 'photo'
    list_display = ('email', 'phone', 'phone_verified', 'full_name', 'is_staff')
    list_filter = ('is_staff', 'phone_verified')
    search_fields = ('email', 'phone', 'full_name')

    ALWAYS_READONLY = (
        'password', 'last_login', 'date_joined', 'created_at', 'updated_at',
        'phone_verified',
    )
    SUPERUSER_ONLY = ('is_superuser', 'is_staff', 'groups', 'user_permissions')

    def get_readonly_fields(self, request, obj=None):
        if request.user.is_superuser:
            return self.ALWAYS_READONLY
        return self.ALWAYS_READONLY + self.SUPERUSER_ONLY

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if self.has_change_permission(request, obj):
            return fields
        return [name for name in fields if name != 'rights_seen']  # consultation seule : rien à enregistrer

    def has_add_permission(self, request):
        # Les comptes naissent de l'inscription (mot de passe haché, OTP) ; un compte créé ici
        # n'aurait pas de mot de passe valide.
        return False

    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except AccountConflict as exc:  # transaction annulée : la page est rechargée avec l'état actuel
            self.message_user(request, str(exc), messages.ERROR)
            if exc.deleted:
                return redirect('admin:identity_user_changelist')
            return redirect('admin:identity_user_change', object_id)

    def _lock_displayed_account(self, obj, form):
        """Verrouille le compte et le relit. Refuse s'il a été supprimé, ou si ses droits ne sont plus ceux de la page
        affichée (`AccountConflict`). Les groupes et permissions enregistrés ensuite sont couverts par ce verrou.

        La fiche de l'admin envoie un `UserAdminForm` (`get_form`) ; tout autre formulaire Django est refusé. Un appel
        direct de `save_model` par du code n'a pas de page à comparer : il garde le verrou et le refus d'un compte
        supprimé."""
        current = services.lock_and_reload_account(obj.pk)
        if current is None:
            raise AccountConflict("Ce compte vient d'être supprimé : rien n'a été enregistré.", deleted=True)
        if isinstance(form, forms.BaseForm) and not (isinstance(form, UserAdminForm) and form.shows_rights_of(current)):
            raise AccountConflict(
                "Les droits de ce compte ont changé depuis l'affichage de la page : rien n'a été enregistré. "
                "Vérifiez-les, puis recommencez.")
        return current

    def save_model(self, request, obj, form, change):
        """N'écrit que les champs modifiés d'un compte verrouillé, sans appeler le `save()` complet de `ModelAdmin` : il
        rétablirait ce qu'une autre requête vient de changer, ou recréerait un compte supprimé."""
        changed = form.changed_data
        with transaction.atomic():
            if 'is_active' in changed:
                services.lock_organizations_led_by(obj.pk)  # organisations avant le compte (ADR 0010 §11)
            current = self._lock_displayed_account(obj, form)
            if not changed:
                return
            if self.uploaded_image in changed:
                delete_image_after_commit(current.photo, f"le compte {obj.pk}")
            fields = [field.name for field in obj._meta.concrete_fields if field.name in changed]
            obj.save(update_fields=[*fields, 'updated_at'])
            if 'is_active' in changed:
                # Modification directe de `is_active` : la visibilité des offres suit (ADR 0006, A7/A9).
                services.announce_account_status(obj.pk, obj.is_active, request.user)
        if 'is_active' in changed and not obj.is_active:
            # Même effet que `set_account_active` (décision S3, L1-01-B7) : les attentes de confirmation créées par ce
            # compte sont rejetées, après la transaction, organisation par organisation.
            services.reject_awaiting_invitations_of_account(obj.pk, actor=request.user)
        record_audit(
            request.user, 'USER_ADMIN_CHANGED', target=obj, details="Champs modifiés : " + ', '.join(sorted(changed)),
        )

    # Données propres au compte, en lecture seule dans leur admin (aucune suppression directe) mais qui partent avec lui
    # (CASCADE) : leur droit de suppression n'est pas exigé, sinon la suppression du compte serait refusée (403), même à
    # un superutilisateur. Absents, donc la suppression reste refusée :
    # - `Membership` : DETTE suivie dans L1-18 (fermeture de compte). L'ADR 0006 §17.5 point 1 prévoit qu'un compte soit
    #   supprimable après avoir quitté ses organisations, or la ligne `REVOKED` conservée au départ bloque encore ;
    # - `PrimaryAdminNomination` : décision de l'équipe Vérification, à conserver ;
    # - `ProviderProfile` : `events` et `subscriptions` le désignent par UUID, donc ses billets vendus et ses abonnés
    #   payants ne sont ni contrôlés par `assert_account_removable`, ni affichés dans la confirmation. Le supprimer les
    #   rendrait ingérables (contrôle des billets, annulation, remboursement). À n'ajouter que lorsque
    #   `account_removal_blockers` lira les obligations de clôture du prestataire.
    CASCADE_WITH_ACCOUNT = (ContactConsent, LegalAcceptance)

    def get_deleted_objects(self, objs, request):
        # Le droit sur `User` et `assert_account_removable` restent vérifiés.
        deleted, model_count, perms_needed, protected = super().get_deleted_objects(objs, request)
        perms_needed.difference_update(model._meta.verbose_name for model in self.CASCADE_WITH_ACCOUNT)
        return deleted, model_count, perms_needed, protected

    def _audit_refusal(self, request, obj, exc):
        """Refus de suppression journalisé (règle 12) : code stable seulement, aucune donnée personnelle."""
        record_audit(
            request.user, 'USER_ADMIN_DELETE_REFUSED', target=obj, details=f"code={getattr(exc.detail, 'code', '')}",
        )

    def delete_view(self, request, object_id, extra_context=None):
        # Un compte non supprimable (seul administrateur principal, sanction en cours, signalement grave ouvert) est
        # refusé. Le droit de suppression est contrôlé AVANT cette garde : sinon son message apprendrait à un membre du
        # personnel sans ce droit qu'un compte est sanctionné ou signalé.
        if request.method == 'POST':
            obj = self.get_object(request, unquote(object_id))
            if obj is not None:
                if not self.has_delete_permission(request, obj):
                    raise PermissionDenied
                try:
                    services.assert_account_removable(obj)
                except services.OrganizationError as exc:
                    self._audit_refusal(request, obj, exc)
                    self.message_user(request, exc.detail, messages.ERROR)
                    return redirect('admin:identity_user_change', obj.pk)
        return super().delete_view(request, object_id, extra_context)

    def _delete_one(self, request, obj):
        """Droit de suppression, garde, puis suppression, trace comprise, dans une seule transaction : une suppression
        qui échoue (refus de la garde, y compris par le récepteur `pre_delete`) ne laisse aucune trace de suppression."""
        if not self.has_delete_permission(request, obj):
            raise PermissionDenied  # avant la garde, comme dans `delete_view`
        services.assert_account_removable(obj)
        with transaction.atomic():
            record_audit(request.user, 'USER_ADMIN_DELETED', target=obj, details=f"Compte supprimé ({obj.pk}).")
            obj.delete()

    def delete_model(self, request, obj):
        try:
            self._delete_one(request, obj)
        except services.OrganizationError as exc:
            self._audit_refusal(request, obj, exc)
            self.message_user(request, exc.detail, messages.ERROR)

    def delete_queryset(self, request, queryset):
        # Suppression en masse (action « supprimer la sélection ») : une transaction et une trace par compte ; les
        # comptes non supprimables (seul administrateur principal, sanction en cours, signalement grave ouvert) sont
        # ignorés et signalés.
        blocked = 0
        for obj in queryset:
            try:
                self._delete_one(request, obj)
            except services.OrganizationError as exc:
                self._audit_refusal(request, obj, exc)
                blocked += 1
        if blocked:
            self.message_user(
                request,
                f"{blocked} compte(s) non supprimé(s) : seul administrateur principal d'une organisation, "
                "sanction en cours ou signalement grave ouvert.",
                messages.WARNING,
            )


@admin.register(KycDocument)
class KycDocumentAdmin(admin.ModelAdmin):
    """Consultation seule : ni fichier, ni saisie des décisions (voir KycDecisionView).

    Pièces d'organisation (KYB) : visibles seulement par le personnel qui détient `review_kycdocument`
    (liste et fiche), et chaque consultation d'une fiche est journalisée (règle 12). Aucun contact de membre
    n'est affiché."""

    list_display = ('organization', 'document_type', 'status', 'reviewed_by', 'created_at')
    list_filter = ('status', 'document_type')
    search_fields = ('organization__name',)
    exclude = ('file', 'uploaded_by')
    list_select_related = ('organization', 'reviewed_by')
    readonly_fields = (
        'organization', 'document_type', 'status', 'rejection_reason',
        'reviewed_by', 'reviewed_at', 'expires_at', 'created_at', 'updated_at',
    )

    @staticmethod
    def _may_see_organization_documents(request):
        return request.user.has_perm(REVIEW_KYC_PERMISSION)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not self._may_see_organization_documents(request):
            queryset = queryset.none()  # toute pièce est rattachée à une organisation
        return queryset

    def has_view_permission(self, request, obj=None):
        if obj is not None and not self._may_see_organization_documents(request):
            return False
        return super().has_view_permission(request, obj)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        response = super().change_view(request, object_id, form_url, extra_context)
        if request.method == 'GET' and response.status_code == 200:
            document = KycDocument.objects.filter(pk=object_id).first()
            if document is not None:
                record_audit(
                    request.user, 'KYC_ADMIN_VIEWED', target=document,
                    details=f"organization={document.organization_id}; document_type={document.document_type}",
                    context=(CONTEXT_ORGANIZATION, document.organization_id),
                )
        return response

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(KycDecision)
class KycDecisionAdmin(admin.ModelAdmin):
    """Historique des décisions KYB : lecture seule, réservée à `review_kycdocument` (aucune donnée de pièce)."""

    list_display = ('organization', 'document_type', 'decision', 'decided_by', 'created_at')
    list_filter = ('decision', 'document_type')
    search_fields = ('organization__name',)
    list_select_related = ('organization', 'decided_by')

    def has_module_permission(self, request):
        return request.user.has_perm(REVIEW_KYC_PERMISSION)

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm(REVIEW_KYC_PERMISSION)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OtpCode)
class OtpCodeAdmin(admin.ModelAdmin):
    list_display = ('phone', 'purpose', 'is_used', 'attempts', 'created_at', 'expires_at')
    list_filter = ('purpose', 'is_used')
    search_fields = ('phone',)
    exclude = ('code_hash',)

    def get_queryset(self, request):
        # Les codes de vérification du numéro de contact portent un numéro à ne pas exposer (LEG-PRV-12).
        return super().get_queryset(request).exclude(purpose=OtpCode.PURPOSE_CONTACT_VERIFY)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ContactConsent)
class ContactConsentAdmin(admin.ModelAdmin):
    """Consultation seule (ADR 0005, C12) : jamais le numéro, seulement les 4 derniers chiffres de preuve.
    `ContactPoint` n'est volontairement pas enregistré dans l'admin (LEG-PRV-12)."""

    list_display = ('user', 'organization', 'channel', 'is_granted', 'text_version', 'granted_at', 'revoked_at', 'revoked_reason')
    list_filter = ('channel', 'is_granted', 'revoked_reason')
    readonly_fields = (
        'user', 'organization', 'granted_by', 'channel', 'is_granted', 'text_version', 'granted_at', 'revoked_at',
        'phone_last4',
        'revoked_reason', 'created_at', 'updated_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LegalAcceptance)
class LegalAcceptanceAdmin(admin.ModelAdmin):
    """Acceptations des textes légaux (ECA-04) : consultation seule, preuve du consentement."""

    list_display = ('user', 'document', 'version', 'accepted_at', 'source')
    list_filter = ('document', 'version', 'source')
    list_select_related = ('user',)
    readonly_fields = ('user', 'document', 'version', 'accepted_at', 'source', 'created_at', 'updated_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyAdmin(admin.ModelAdmin):
    """Consultation seule : ni ajout, ni modification, ni suppression."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class SuspensionForm(forms.Form):
    """Suspension totale (ADR 0011) : catégorie configurable, motif communiqué, divulgation, note interne."""

    category = forms.ChoiceField(label="Catégorie", choices=())
    communicated_reason = forms.CharField(
        label="Motif communiqué aux administrateurs", max_length=500, required=False, widget=forms.Textarea,
        help_text="Ne mentionnez ni une autre personne, ni une sanction de compte, ni un moyen d'enquête.",
    )
    disclosure = forms.ChoiceField(label="Divulgation", choices=OrganizationRestriction.DISCLOSURE_CHOICES)
    internal_note = forms.CharField(
        label="Note interne (personnel seul)", max_length=2000, required=False, widget=forms.Textarea,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].choices = [
            (c.code, c.label) for c in RestrictionCategory.objects.filter(is_active=True)
        ]


class StaffArchiveForm(forms.Form):
    """Archivage par décision du personnel (ADR 0011 §6.3) : motif codé fermé, aucun texte libre."""

    reason_code = forms.ChoiceField(label="Motif de l'archivage", choices=[
        ('duplicate', "Doublon"), ('fraud_confirmed', "Fraude confirmée"), ('legal_decision', "Décision légale"),
        ('orphaned_unresolved', "Organisation sans administrateur non régularisée"), ('other', "Autre motif"),
    ])


class LiftSuspensionForm(forms.Form):
    lift_reason = forms.ChoiceField(label="Motif de levée", choices=[
        ('resolved', "Résolu"), ('appeal_upheld', "Recours accepté"), ('issued_in_error', "Posée par erreur"),
        ('superseded', "Remplacée"), ('other', "Autre"),
    ])


RESTRICTION_CONSIGNE = "Ne mentionnez ni une autre personne, ni une sanction de compte, ni un moyen d'enquête."
_DATETIME_WIDGET = forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')
_DATETIME_FORMATS = ['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d']


class RestrictionForm(forms.Form):
    """Pose d'une restriction CIBLÉE ou totale (ADR 0011 §4.2, §4.4) : mesure de la liste fermée, catégorie configurable,
    motif communiqué, divulgation, action requise (compatibilité contrôlée par le service, C1), recours, échéance, note
    interne."""

    measure = forms.ChoiceField(label="Mesure", choices=capabilities.MEASURE_CHOICES)
    category = forms.ChoiceField(label="Catégorie", choices=())
    communicated_reason = forms.CharField(
        label="Motif communiqué aux administrateurs", max_length=500, required=False, widget=forms.Textarea,
        help_text=RESTRICTION_CONSIGNE,
    )
    disclosure = forms.ChoiceField(label="Divulgation", choices=OrganizationRestriction.DISCLOSURE_CHOICES)
    required_action = forms.ChoiceField(
        label="Action requise", required=False,
        choices=[('', "Celle de la catégorie")] + list(OrganizationRestriction.ACTION_CHOICES),
    )
    required_action_detail = forms.CharField(
        label="Précision sur l'action requise", max_length=300, required=False, help_text=RESTRICTION_CONSIGNE,
    )
    appeal_mode = forms.ChoiceField(label="Recours", choices=OrganizationRestriction.APPEAL_CHOICES)
    ends_at = forms.DateTimeField(
        label="Échéance (vide : jusqu'à la levée)", required=False, widget=_DATETIME_WIDGET,
        input_formats=_DATETIME_FORMATS,
    )
    internal_note = forms.CharField(
        label="Note interne (personnel seul)", max_length=2000, required=False, widget=forms.Textarea,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].choices = [
            (c.code, c.label) for c in RestrictionCategory.objects.filter(is_active=True)
        ]


class UpdateRestrictionForm(forms.Form):
    """Modification de ce qui est communiqué (§5.2) : seuls les champs renseignés changent ; jamais la mesure, la catégorie
    ni le périmètre (lever puis reposer)."""

    communicated_reason = forms.CharField(
        label="Motif communiqué", max_length=500, required=False, widget=forms.Textarea, help_text=RESTRICTION_CONSIGNE,
    )
    disclosure = forms.ChoiceField(
        label="Divulgation", required=False, choices=[('', "Inchangée")] + list(OrganizationRestriction.DISCLOSURE_CHOICES),
    )
    required_action = forms.ChoiceField(
        label="Action requise", required=False, choices=[('', "Inchangée")] + list(OrganizationRestriction.ACTION_CHOICES),
    )
    required_action_detail = forms.CharField(
        label="Précision sur l'action requise", max_length=300, required=False, help_text=RESTRICTION_CONSIGNE,
    )
    appeal_mode = forms.ChoiceField(
        label="Recours", required=False, choices=[('', "Inchangé")] + list(OrganizationRestriction.APPEAL_CHOICES),
    )
    ends_at = forms.DateTimeField(
        label="Nouvelle échéance", required=False, widget=_DATETIME_WIDGET, input_formats=_DATETIME_FORMATS,
    )
    clear_ends_at = forms.BooleanField(label="Retirer l'échéance (jusqu'à la levée)", required=False)

    def changes(self) -> dict:
        data = self.cleaned_data
        changes = {name: data[name] for name in (
            'communicated_reason', 'required_action_detail', 'disclosure', 'required_action', 'appeal_mode',
        ) if data.get(name)}
        if data.get('clear_ends_at'):
            changes['ends_at'] = None
        elif data.get('ends_at'):
            changes['ends_at'] = data['ends_at']
        return changes


class LiftRestrictionForm(forms.Form):
    lift_reason = forms.ChoiceField(label="Motif de levée", choices=[
        ('resolved', "Résolu"), ('appeal_upheld', "Recours accepté"), ('issued_in_error', "Posée par erreur"),
        ('superseded', "Remplacée"), ('reverification_done', "Revérification effectuée"), ('other', "Autre"),
    ])


class AssuranceLevelForm(forms.Form):
    level = forms.ChoiceField(label="Niveau d'assurance", choices=Organization.ASSURANCE_CHOICES)
    reason_code = forms.ChoiceField(label="Motif", choices=[
        ('regulated_sector', "Secteur réglementé"), ('public_entity', "Entité publique"),
        ('risk_signal', "Signal de risque"), ('documents_reviewed', "Pièces examinées"), ('other', "Autre"),
    ])


class NominationDecisionForm(forms.Form):
    reason_code = forms.ChoiceField(label="Motif", choices=[
        ('authority_confirmed', "Autorité confirmée"), ('authority_not_established', "Autorité non établie"),
        ('documents_required', "Pièces nécessaires"), ('conflict_detected', "Conflit détecté"), ('other', "Autre"),
    ])


class RestorationRequestForm(forms.Form):
    """Enregistrement d'une demande de restauration reçue par l'aide (ADR 0011 §6.6) : motif codé, référence opaque du
    dossier, compte demandeur facultatif (identifiant), note interne (personnel seul)."""

    ground = forms.ChoiceField(label="Motif de la demande", choices=OrganizationRestorationRequest.GROUND_CHOICES)
    support_case_ref = forms.CharField(label="Référence du dossier d'aide", max_length=64, required=False)
    requester_id = forms.UUIDField(label="Identifiant du compte demandeur (facultatif)", required=False)
    internal_note = forms.CharField(
        label="Note interne (personnel seul)", max_length=2000, required=False, widget=forms.Textarea,
    )


class RestorationChecksForm(forms.Form):
    """Contrôles de Q34 : les quatre cochés pour passer à la décision ; revérification exigée par défaut (D6 b)."""

    data_available = forms.BooleanField(label="Les données de l'organisation sont disponibles", required=False)
    organization_identity = forms.BooleanField(label="L'identité de l'organisation est établie", required=False)
    representative_authority = forms.BooleanField(label="L'autorité du représentant est établie", required=False)
    restrictions_reviewed = forms.BooleanField(label="Les restrictions en vigueur ont été examinées", required=False)
    reverification_required = forms.BooleanField(
        label="Exiger une revérification avant de rendre l'organisation publique", required=False, initial=True,
        help_text="À décocher seulement avec une note interne qui en donne la raison.",
    )
    internal_note = forms.CharField(
        label="Note interne (personnel seul)", max_length=2000, required=False, widget=forms.Textarea,
    )


class RestorationRejectForm(forms.Form):
    decision_reason = forms.ChoiceField(label="Motif du refus", choices=[
        ('authority_not_established', "Autorité non établie"), ('data_unavailable', "Données indisponibles"),
        ('restriction_prevents', "Une restriction l'empêche"), ('new_entity_required', "Nouvelle entité requise"),
        ('other', "Autre"),
    ])


class NameChangeRejectForm(forms.Form):
    decision_reason = forms.ChoiceField(label="Motif du refus", choices=[
        ('documents_insufficient', "Pièces insuffisantes"), ('authority_not_established', "Autorité non établie"),
        ('new_entity_required', "Nouvelle entité requise"), ('protected_name_conflict', "Conflit avec un nom protégé"),
        ('other', "Autre"),
    ])


def _action_form(model_admin, request, queryset, form_class, action, title, submit_label, apply, intro=''):
    """Action d'admin en deux étapes : formulaire de codes fermés, puis application par le service (audité)."""
    form = form_class(request.POST if 'apply' in request.POST else None)
    if 'apply' in request.POST and form.is_valid():
        apply(form.cleaned_data)
        return None
    return TemplateResponse(request, 'admin/identity/action_form.html', {
        **model_admin.admin_site.each_context(request), 'title': title, 'form': form, 'count': queryset.count(),
        'opts': model_admin.model._meta, 'selected': request.POST.getlist('_selected_action'), 'action': action,
        'submit_label': submit_label, 'intro': intro, 'select_across': request.POST.get('select_across', '0'),
    })


def _first_validation_message(exc):
    """Premier message d'une erreur de champ du service (texte statique français, jamais une donnée saisie) : le personnel
    sait ainsi pourquoi une combinaison est refusée (ex. action requise incompatible avec la mesure)."""
    if isinstance(exc, serializers.ValidationError) and isinstance(exc.detail, dict):
        for value in exc.detail.values():
            first = value[0] if isinstance(value, (list, tuple)) and value else value
            return str(first)
    return None


def _run_each(model_admin, request, queryset, func, noun="organisation(s)"):
    """Applique `func` élément par élément (une transaction de service chacun) ; compte rendu sans donnée personnelle."""
    done, failed, reason = 0, 0, None
    for obj in queryset:
        try:
            func(obj)
            done += 1
        except (ContextDenied, services.OrganizationError, serializers.ValidationError) as exc:
            failed += 1
            reason = reason or _first_validation_message(exc)
    if done:
        model_admin.message_user(request, f"{done} {noun} traitée(s).", messages.SUCCESS)
    if failed:
        model_admin.message_user(
            request,
            f"{failed} {noun} non traitée(s) (état incompatible, conflit d'intérêts ou droit manquant)."
            + (f" Refus : {reason}" if reason else ""),
            messages.WARNING,
        )


@admin.register(Organization)
class OrganizationAdmin(ReadOnlyAdmin):
    """Lecture seule (ADR 0006, 11.4). Le personnel suspend et réactive par les actions ci-dessous, qui
    passent par les services (journal d'audit et événement de statut), réservées à la permission
    `identity.impose_organizationrestriction` et `identity.lift_organizationrestriction`. Le nom et les coordonnées des membres ne sont pas affichés.

    File de revue de création (ADR 0010 D8) : filtre « Revue de création : En revue » ; levée par l'action dédiée
    (permission `identity.review_organization_creation`, service audité). Le refus d'une organisation douteuse passe
    par la suspension (motif « Modération »). Le nombre de créations du compte n'est pas affiché.

    Niveau d'assurance (ADR 0010 D6) : interne, jamais public ; fixé par l'action dédiée (permission
    `identity.set_assurance_level`, groupe « Vérification », motif fermé, service audité)."""

    list_display = (
        'name', 'org_type', 'lifecycle_status', 'suspended', 'creation_review_status', 'primary_admin_state', 'assurance_level', 'created_at',
    )
    list_filter = ('lifecycle_status', 'public_visibility_blocked', 'creation_review_status', 'primary_admin_state', 'assurance_level', 'org_type')
    search_fields = ('name',)
    exclude = ('logo', 'nif', 'created_by', 'legacy_business_profile_id')
    actions = [
        'suspend_selected', 'restrict_selected', 'lift_suspension_selected', 'clear_creation_review_selected',
        'set_assurance_level_selected', 'archive_selected', 'request_restoration_selected',
    ]

    @admin.display(boolean=True, description="Suspendue")
    def suspended(self, obj):
        return services.get_restriction_summary(obj)['suspended']

    def has_suspend_permission(self, request):
        return request.user.has_perm(services.IMPOSE_PERMISSION)

    def has_lift_permission(self, request):
        return request.user.has_perm(services.LIFT_PERMISSION)

    def has_archive_permission(self, request):
        return request.user.has_perm(services.ARCHIVE_STAFF_PERMISSION)

    def has_request_restoration_permission(self, request):
        return services.has_verification_permission(request.user, services.PREPARE_RESTORATION_PERMISSION)

    def has_review_creation_permission(self, request):
        return services.has_verification_permission(request.user, services.REVIEW_CREATION_PERMISSION)

    def has_set_assurance_permission(self, request):
        return services.has_verification_permission(request.user, services.SET_ASSURANCE_PERMISSION)

    def _set_level(self, request, organization, data):
        services.set_organization_assurance_level(request.user, organization.pk, data['level'], data['reason_code'])
        organization.refresh_from_db()
        effective = services.assurance_level_effective(organization)
        if effective != data['level']:
            # Le niveau effectif reste celui des catégories sensibles de l'organisation (revue S4).
            self.message_user(
                request,
                f"« {organization.name} » : niveau demandé {data['level']}, niveau effectif {effective} (catégorie à "
                "vérification renforcée).",
                messages.WARNING,
            )

    @admin.action(description="Fixer le niveau d'assurance des organisations sélectionnées",
                  permissions=['set_assurance'])
    def set_assurance_level_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, AssuranceLevelForm, 'set_assurance_level_selected',
            "Fixer le niveau d'assurance", "Appliquer",
            lambda data: _run_each(self, request, queryset, lambda org: self._set_level(request, org, data)),
            intro="Le niveau d'assurance est interne : il n'est jamais affiché publiquement ni lié à un paiement.",
        )

    @admin.action(description="Lever la revue de création des organisations sélectionnées",
                  permissions=['review_creation'])
    def clear_creation_review_selected(self, request, queryset):
        self._run(request, queryset, lambda org: services.clear_organization_creation_review(request.user, org.pk))

    @admin.action(description="Suspendre (suspension totale) les organisations sélectionnées", permissions=['suspend'])
    def suspend_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, SuspensionForm, 'suspend_selected', "Suspendre des organisations", "Suspendre",
            lambda data: self._run(request, queryset, lambda org: services.impose_restriction(
                request.user, org.pk, 'FULL_SUSPENSION', data['category'],
                communicated_reason=data['communicated_reason'], disclosure=data['disclosure'],
                internal_note=data['internal_note'],
            )),
            intro="Ne mentionnez ni une autre personne, ni une sanction de compte, ni un moyen d'enquête.",
        )

    @admin.action(description="Poser une restriction (mesure ciblée ou totale) sur les organisations sélectionnées",
                  permissions=['suspend'])
    def restrict_selected(self, request, queryset):
        def apply(data):
            self._run(request, queryset, lambda org: services.impose_restriction(
                request.user, org.pk, data['measure'], data['category'],
                communicated_reason=data['communicated_reason'], disclosure=data['disclosure'],
                required_action=data['required_action'] or None, required_action_detail=data['required_action_detail'],
                appeal_mode=data['appeal_mode'], ends_at=data['ends_at'], internal_note=data['internal_note'],
            ))

        return _action_form(
            self, request, queryset, RestrictionForm, 'restrict_selected', "Poser une restriction", "Poser", apply,
            intro=RESTRICTION_CONSIGNE,
        )

    @admin.action(description="Archiver (décision du personnel) les organisations sélectionnées", permissions=['archive'])
    def archive_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, StaffArchiveForm, 'archive_selected', "Archiver des organisations", "Archiver",
            lambda data: self._run(
                request, queryset, lambda org: services.archive_by_staff(request.user, org.pk, data['reason_code']),
            ),
            intro="L'archivage ne lève aucune restriction. La restauration passe par une demande à l'aide Connecte+.",
        )

    @admin.action(
        description="Enregistrer une demande de restauration (organisations archivées sélectionnées)",
        permissions=['request_restoration'],
    )
    def request_restoration_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, RestorationRequestForm, 'request_restoration_selected',
            "Enregistrer une demande de restauration", "Enregistrer",
            lambda data: self._run(
                request, queryset,
                lambda org: services.record_restoration_request(
                    request.user, org.pk, data['requester_id'], data['ground'], data['support_case_ref'],
                    data['internal_note'],
                ),
            ),
            intro="La demande est ensuite préparée (contrôles), puis décidée par une AUTRE personne : double contrôle.",
        )

    @admin.action(description="Lever la suspension des organisations sélectionnées", permissions=['lift'])
    def lift_suspension_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, LiftSuspensionForm, 'lift_suspension_selected', "Lever des suspensions", "Lever",
            lambda data: self._run(
                request, queryset, lambda org: services.lift_all_suspensions(request.user, org.pk, data['lift_reason']),
            ),
        )

    def _run(self, request, queryset, func):
        done, failed, reason = 0, 0, None
        for organization in queryset:
            try:
                func(organization)
                done += 1
            except (ContextDenied, services.OrganizationError, serializers.ValidationError) as exc:
                failed += 1
                reason = reason or _first_validation_message(exc)
        if done:
            self.message_user(request, f"{done} organisation(s) modifiée(s).", messages.SUCCESS)
        if failed:
            self.message_user(
                request,
                f"{failed} organisation(s) non modifiée(s) (état incompatible ou droit manquant)."
                + (f" Refus : {reason}" if reason else ""),
                messages.WARNING,
            )


@admin.register(OrganizationCreationReview)
class OrganizationCreationReviewAdmin(ReadOnlyAdmin):
    """File de revue de l'équipe Vérification (ADR 0010 D8, report B8 c) : les seules organisations retenues en revue de
    création, sans ouvrir le journal d'audit. Ni le nombre de créations du compte, ni le créateur, ni le NIF ne sont
    affichés. Levée par l'action dédiée (service audité, conflit d'intérêts contrôlé)."""

    list_display = ('name', 'org_type', 'lifecycle_status', 'created_at')
    list_filter = ('org_type', 'lifecycle_status')
    search_fields = ('name',)
    ordering = ('created_at',)
    exclude = ('logo', 'nif', 'created_by', 'legacy_business_profile_id')
    actions = ['clear_creation_review_selected']

    def get_queryset(self, request):
        return super().get_queryset(request).filter(creation_review_status=Organization.CREATION_REVIEW_PENDING)

    def has_review_creation_permission(self, request):
        return services.has_verification_permission(request.user, services.REVIEW_CREATION_PERMISSION)

    @admin.action(description="Lever la revue de création des organisations sélectionnées",
                  permissions=['review_creation'])
    def clear_creation_review_selected(self, request, queryset):
        _run_each(
            self, request, queryset, lambda org: services.clear_organization_creation_review(request.user, org.pk),
        )


@admin.register(PrimaryAdminNomination)
class PrimaryAdminNominationAdmin(ReadOnlyAdmin):
    """Nominations d'un administrateur principal (ADR 0010 D5, §9.1) : file de l'équipe Vérification (filtre « Statut :
    En attente de vérification »). Lecture seule ; aucun compte (cible, initiateur, réviseur) ni nom n'est affiché.
    Décision par les actions dédiées (permission `identity.review_primaryadminnomination`, motif fermé, service audité
    qui refuse tout conflit d'intérêts et revérifie toutes les conditions)."""

    list_display = ('organization', 'kind', 'status', 'requires_review', 'expires_at', 'created_at')
    list_filter = ('status', 'kind', 'requires_review')
    search_fields = ('organization__name',)
    list_select_related = ('organization',)
    ordering = ('expires_at',)
    exclude = ('target_membership', 'target_user', 'initiated_by', 'reviewed_by', 'closed_by')
    actions = ['approve_selected', 'reject_selected']

    def has_review_nomination_permission(self, request):
        return services.has_verification_permission(request.user, services.REVIEW_NOMINATION_PERMISSION)

    def get_queryset(self, request):
        """Les dossiers où le membre du personnel est en conflit d'intérêts (organisation créée, membre actuel ou
        ancien, attente de confirmation, initiateur ou cible) ne lui sont pas présentés (revue S4)."""
        conflicts = services.reviewer_conflict_organization_ids(request.user)
        return super().get_queryset(request).exclude(
            Q(organization_id__in=conflicts) | Q(initiated_by_id=request.user.pk) | Q(target_user_id=request.user.pk),
        )

    def _decide(self, request, queryset, decision, action, title, label):
        return _action_form(
            self, request, queryset, NominationDecisionForm, action, title, label,
            lambda data: _run_each(
                self, request, queryset,
                lambda nomination: services.review_primary_admin_nomination(
                    request.user, nomination.pk, decision, data['reason_code'],
                ),
                noun="nomination(s)",
            ),
        )

    @admin.action(description="Approuver les nominations sélectionnées", permissions=['review_nomination'])
    def approve_selected(self, request, queryset):
        return self._decide(request, queryset, 'APPROVE', 'approve_selected', "Approuver des nominations", "Approuver")

    @admin.action(description="Rejeter les nominations sélectionnées", permissions=['review_nomination'])
    def reject_selected(self, request, queryset):
        return self._decide(request, queryset, 'REJECT', 'reject_selected', "Rejeter des nominations", "Rejeter")


class HighAssuranceCategoryForm(forms.ModelForm):
    class Meta:
        model = HighAssuranceCategory
        fields = ('category_id', 'level', 'note')

    def clean_category_id(self):
        from apps.catalog import services as catalog

        value = self.cleaned_data['category_id']
        if not catalog.existing_category_ids([value]):
            raise forms.ValidationError("Catégorie inconnue.")
        return value


@admin.register(HighAssuranceCategory)
class HighAssuranceCategoryAdmin(admin.ModelAdmin):
    """Catégories à vérification renforcée (ADR 0010 §4.6, règle 11), éditées par l'équipe Vérification ; chaque
    changement est journalisé (règle 12). Aucune valeur semée : liste fournie par le client."""

    form = HighAssuranceCategoryForm
    list_display = ('category_id', 'level', 'note', 'updated_at')
    list_filter = ('level',)

    # Toute écriture passe par le service unique de `governance` (niveau acquis conservé, audit ; correction S4).
    def save_model(self, request, obj, form, change):
        services.save_high_assurance_category(request.user, obj)

    def delete_model(self, request, obj):
        services.delete_high_assurance_category(request.user, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            services.delete_high_assurance_category(request.user, obj)


@admin.register(Membership)
class MembershipAdmin(ReadOnlyAdmin):
    """Lecture seule : le personnel n'attribue aucun rôle et ne voit ni téléphone ni e-mail de membre."""

    list_display = ('organization', 'role', 'status', 'end_reason', 'joined_at', 'ended_at')
    list_filter = ('role', 'status')
    exclude = ('user', 'added_by', 'ended_by')


@admin.register(OrganizationInvitation)
class OrganizationInvitationAdmin(ReadOnlyAdmin):
    """Lecture seule (ADR 0008, 13) : ni l'empreinte du jeton, ni l'étiquette, ni les comptes (émetteur, personne qui a
    accepté, confirmateur, auteur de la clôture) ne sont affichés."""

    list_display = ('organization', 'role', 'status', 'expires_at', 'confirmation_expires_at', 'closed_at')
    list_filter = ('status', 'role')
    exclude = (
        'token_hash', 'label', 'created_by', 'closed_by', 'accepted_by', 'confirmed_by', 'confirmation_code_hash',
        'confirmation_code_failures',
    )


@admin.register(ProviderProfile)
class ProviderProfileAdmin(ReadOnlyAdmin):
    list_display = ('display_name', 'status', 'created_at')
    list_filter = ('status',)
    exclude = ('user',)


@admin.register(OrganizationDocumentRequirement)
class OrganizationDocumentRequirementAdmin(admin.ModelAdmin):
    """Pièces exigées par type d'organisation (règle 11) ; chaque modification est journalisée (règle 12)."""

    list_display = ('org_type', 'document_type', 'position', 'validity_months')
    list_filter = ('org_type',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        record_audit(
            request.user, 'DOC_REQUIREMENT_CHANGED', target=obj,
            details=f"org_type={obj.org_type}; document_type={obj.document_type}; position={obj.position}",
        )

    def delete_model(self, request, obj):
        record_audit(
            request.user, 'DOC_REQUIREMENT_DELETED', target=obj,
            details=f"org_type={obj.org_type}; document_type={obj.document_type}",
        )
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        # Suppression en masse : une trace par ligne (règle 12).
        for obj in queryset:
            record_audit(
                request.user, 'DOC_REQUIREMENT_DELETED', target=obj,
                details=f"org_type={obj.org_type}; document_type={obj.document_type}",
            )
        super().delete_queryset(request, queryset)


CREATION_REVIEW_SETTINGS_PERMISSION = 'identity.change_creation_review_settings'


@admin.register(IdentitySettings)
class IdentitySettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    """Réglages d'identité (règle 11). Séparation des fonctions (ADR 0010 D8, report B8 a) : les seuils internes de la
    revue de création ne sont modifiables qu'avec `identity.change_creation_review_settings` (groupe « Vérification ») ;
    les autres réglages, qu'avec `identity.change_identitysettings` (groupe « Administrateur »). Un champ sans droit
    est en lecture seule, et toute écriture interdite est refusée côté serveur."""

    list_display = (
        'max_memberships_hard_limit', 'max_categories_per_context', 'org_phone_channels_enabled',
        'kyb_file_retention_days', 'invitation_ttl_days', 'max_pending_invitations', 'invitation_history_days',
        'admin_invitation_confirmation_hours',
    )

    @staticmethod
    def _may_change_review_settings(request):
        # Un superutilisateur n'a pas d'exception : groupe « Vérification » explicite (revue S4).
        return services.has_verification_permission(request.user, CREATION_REVIEW_SETTINGS_PERMISSION)

    @staticmethod
    def _may_change_other_settings(request):
        return request.user.has_perm('identity.change_identitysettings')

    def has_change_permission(self, request, obj=None):
        if is_orphan_row(obj):  # ligne orpheline : lecture seule, réglée par `repair_singleton_settings`
            return False
        return self._may_change_review_settings(request) or self._may_change_other_settings(request)

    def get_readonly_fields(self, request, obj=None):
        readonly = []
        if not self._may_change_review_settings(request):
            readonly.extend(IdentitySettings.CREATION_REVIEW_FIELDS)
        if not self._may_change_other_settings(request):
            readonly.extend(
                field.name for field in IdentitySettings._meta.concrete_fields
                if field.editable and not field.primary_key
                and field.name not in IdentitySettings.CREATION_REVIEW_FIELDS
            )
        return tuple(readonly)

    def save_model(self, request, obj, form, change):
        forbidden = set(form.changed_data) & set(self.get_readonly_fields(request, obj))
        if forbidden:  # défense en profondeur : un champ en lecture seule n'arrive normalement pas dans le formulaire
            raise PermissionDenied("Modification non autorisée de ces réglages.")
        super().save_model(request, obj, form, change)


@admin.register(OrganizationRestriction)
class OrganizationRestrictionAdmin(ReadOnlyAdmin):
    """Restrictions en lecture seule ; la pose passe par les actions de `Organization`, la levée et la modification de ce
    qui est communiqué par les actions ci-dessous (services audités, conflit d'intérêts contrôlé). La note interne et
    l'auteur ne sont affichés qu'ici (personnel)."""

    list_display = ('organization', 'measure', 'category', 'status', 'starts_at', 'ends_at')
    list_filter = ('measure', 'status', 'category')
    list_select_related = ('organization', 'category')
    exclude = ('imposed_by', 'lifted_by')
    actions = ['lift_selected', 'update_selected']

    def has_lift_permission(self, request):
        return request.user.has_perm(services.LIFT_PERMISSION)

    def has_update_permission(self, request):
        return request.user.has_perm(services.IMPOSE_PERMISSION)

    def get_queryset(self, request):
        """Le groupe « Vérification » ne voit (et ne lève) que les restrictions de revérification posées à la
        restauration (ADR 0011 §9) ; la portée est aussi contrôlée par le service."""
        queryset = super().get_queryset(request)
        if services.is_lift_scoped(request.user):
            queryset = queryset.filter(source_type='restoration', category__code=services.RESTORATION_LIFT_CATEGORY)
        return queryset

    @admin.action(description="Lever les restrictions sélectionnées", permissions=['lift'])
    def lift_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, LiftRestrictionForm, 'lift_selected', "Lever des restrictions", "Lever",
            lambda data: _run_each(
                self, request, queryset, lambda item: services.lift_restriction(request.user, item.pk, data['lift_reason']),
                noun="restriction(s)",
            ),
        )

    @admin.action(description="Modifier ce qui est communiqué (restrictions sélectionnées)", permissions=['update'])
    def update_selected(self, request, queryset):
        form = UpdateRestrictionForm(request.POST if 'apply' in request.POST else None)
        if 'apply' in request.POST and form.is_valid():
            changes = form.changes()
            _run_each(
                self, request, queryset,
                lambda item: services.update_restriction_disclosure(request.user, item.pk, **changes),
                noun="restriction(s)",
            )
            return None
        return _action_form(
            self, request, queryset, UpdateRestrictionForm, 'update_selected', "Modifier une restriction", "Modifier",
            lambda data: None, intro=RESTRICTION_CONSIGNE,
        )


@admin.register(OrganizationRestorationRequest)
class OrganizationRestorationRequestAdmin(ReadOnlyAdmin):
    """Demandes de restauration (ADR 0011 D5, §6.6, §9) : lecture seule ; l'équipe Vérification prépare les contrôles
    (permission `identity.prepare_organizationrestorationrequest`), une AUTRE personne, du groupe « Administrateur »,
    décide (permission `identity.decide_organizationrestorationrequest`). Tout passe par les services (double contrôle,
    conflit d'intérêts, revalidation, audit) ; aucun compte n'est affiché. Les dossiers en conflit d'intérêts ne sont pas
    présentés au membre du personnel."""

    list_display = ('organization', 'status', 'ground', 'archived_reason', 'reverification_required', 'created_at')
    list_filter = ('status', 'ground', 'reverification_required')
    search_fields = ('organization__name',)
    list_select_related = ('organization',)
    ordering = ('created_at',)
    exclude = ('requester', 'recorded_by', 'prepared_by', 'decided_by')
    actions = ['prepare_selected', 'approve_selected', 'reject_selected', 'cancel_selected']

    def has_prepare_permission(self, request):
        return services.has_verification_permission(request.user, services.PREPARE_RESTORATION_PERMISSION)

    def has_decide_permission(self, request):
        return request.user.has_perm(services.DECIDE_RESTORATION_PERMISSION)

    def get_queryset(self, request):
        conflicts = services.reviewer_conflict_organization_ids(request.user)
        return super().get_queryset(request).exclude(
            Q(organization_id__in=conflicts) | Q(requester_id=request.user.pk),
        )

    @admin.action(description="Préparer les contrôles des demandes sélectionnées", permissions=['prepare'])
    def prepare_selected(self, request, queryset):
        form = RestorationChecksForm(request.POST if 'apply' in request.POST else None)
        if 'apply' in request.POST and form.is_valid():
            data = form.cleaned_data
            checks = {name: data[name] for name in services.RESTORATION_CHECK_NAMES}
            _run_each(
                self, request, queryset,
                lambda item: services.complete_restoration_checks(
                    request.user, item.pk, checks, data['reverification_required'], data['internal_note'] or None,
                ),
                noun="demande(s)",
            )
            return None
        return _action_form(
            self, request, queryset, RestorationChecksForm, 'prepare_selected', "Préparer les contrôles", "Enregistrer",
            lambda data: None,
        )

    @admin.action(description="Approuver (restaurer) les demandes sélectionnées", permissions=['decide'])
    def approve_selected(self, request, queryset):
        if 'apply' in request.POST:
            _run_each(
                self, request, queryset,
                lambda item: services.decide_restoration(request.user, item.pk, 'APPROVE', 'restored'),
                noun="demande(s)",
            )
            return None
        return _action_form(
            self, request, queryset, forms.Form, 'approve_selected', "Restaurer des organisations", "Restaurer",
            lambda data: None,
            intro="L'organisation rouvre telle quelle ; aucune restriction n'est levée. Si une revérification est exigée, "
                  "elle reste non publique jusqu'à la levée de la restriction de revérification.",
        )

    @admin.action(description="Refuser les demandes sélectionnées", permissions=['decide'])
    def reject_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, RestorationRejectForm, 'reject_selected', "Refuser des demandes", "Refuser",
            lambda data: _run_each(
                self, request, queryset,
                lambda item: services.decide_restoration(request.user, item.pk, 'REJECT', data['decision_reason']),
                noun="demande(s)",
            ),
        )

    @admin.action(description="Retirer les demandes sélectionnées", permissions=['prepare'])
    def cancel_selected(self, request, queryset):
        if 'apply' in request.POST:
            _run_each(
                self, request, queryset, lambda item: services.cancel_restoration_request(request.user, item.pk),
                noun="demande(s)",
            )
            return None
        return _action_form(
            self, request, queryset, forms.Form, 'cancel_selected', "Retirer des demandes", "Retirer",
            lambda data: None,
        )


@admin.register(OrganizationNameChangeRequest)
class OrganizationNameChangeRequestAdmin(ReadOnlyAdmin):
    """Demandes de changement de nom (ADR 0011 D9, L1-20-B5) : lecture seule ; l'équipe « Vérification » décide (permission
    `identity.review_organizationnamechangerequest`) : approuver, demander des pièces, refuser. Tout passe par les services
    (conflit d'intérêts, double contrôle avec la validation des pièces, revalidation sous verrou, audit sans nom). Le nom
    actuel et le nom proposé sont affichés au seul personnel autorisé ; aucun compte n'est affiché. Les dossiers en conflit
    d'intérêts ne sont pas présentés. Les pièces se valident dans la file KYC (`review_kycdocument`)."""

    list_display = ('organization', 'change_type', 'status', 'reason_code', 'created_at')
    list_filter = ('status', 'change_type', 'reason_code')
    search_fields = ('organization__name',)
    list_select_related = ('organization',)
    ordering = ('created_at',)
    exclude = ('requested_by', 'reviewed_by')
    actions = ['approve_selected', 'documents_required_selected', 'reject_selected']

    def has_review_permission(self, request):
        return services.has_verification_permission(request.user, services.REVIEW_NAME_CHANGE_PERMISSION)

    def has_view_permission(self, request, obj=None):
        return self.has_review_permission(request) and super().has_view_permission(request, obj)

    def get_queryset(self, request):
        conflicts = services.reviewer_conflict_organization_ids(request.user)
        return super().get_queryset(request).exclude(
            Q(organization_id__in=conflicts) | Q(requested_by_id=request.user.pk),
        )

    @admin.action(description="Approuver les demandes sélectionnées (appliquer le nouveau nom)", permissions=['review'])
    def approve_selected(self, request, queryset):
        if 'apply' in request.POST:
            _run_each(
                self, request, queryset,
                lambda item: services.review_name_change_request(request.user, item.pk, services.NAME_CHANGE_APPROVE),
                noun="demande(s)",
            )
            return None
        return _action_form(
            self, request, queryset, forms.Form, 'approve_selected', "Approuver des changements de nom", "Approuver",
            lambda data: None,
            intro="Le nouveau nom est appliqué. Les vérifications obtenues pour l'ancien nom sont retirées (sauf pour une "
                  "simple correction de faute de frappe) : le nouveau nom n'hérite de rien.",
        )

    @admin.action(description="Demander des pièces pour les demandes sélectionnées", permissions=['review'])
    def documents_required_selected(self, request, queryset):
        if 'apply' in request.POST:
            _run_each(
                self, request, queryset,
                lambda item: services.review_name_change_request(
                    request.user, item.pk, services.NAME_CHANGE_DOCUMENTS_REQUIRED,
                ),
                noun="demande(s)",
            )
            return None
        return _action_form(
            self, request, queryset, forms.Form, 'documents_required_selected', "Demander des pièces", "Demander",
            lambda data: None,
        )

    @admin.action(description="Refuser les demandes sélectionnées", permissions=['review'])
    def reject_selected(self, request, queryset):
        return _action_form(
            self, request, queryset, NameChangeRejectForm, 'reject_selected', "Refuser des demandes", "Refuser",
            lambda data: _run_each(
                self, request, queryset,
                lambda item: services.review_name_change_request(
                    request.user, item.pk, services.NAME_CHANGE_REJECT, data['decision_reason'],
                ),
                noun="demande(s)",
            ),
        )


@admin.register(OrganizationNameHistory)
class OrganizationNameHistoryAdmin(ReadOnlyAdmin):
    """Historique des noms (append-only, anti-usurpation) : lecture seule, réservé au personnel qui peut examiner les
    demandes de changement de nom ; aucun compte n'est affiché."""

    list_display = ('organization', 'change_type', 'created_at')
    list_filter = ('change_type',)
    search_fields = ('organization__name',)
    list_select_related = ('organization',)
    ordering = ('-created_at',)
    exclude = ('applied_by', 'request')

    def has_view_permission(self, request, obj=None):
        return services.has_verification_permission(request.user, services.REVIEW_NAME_CHANGE_PERMISSION) and super().has_view_permission(request, obj)


@admin.register(RestrictionCategory)
class RestrictionCategoryAdmin(admin.ModelAdmin):
    """Catégories de restriction (règle 11, ADR 0011 §4.3) : libellé, explication affichée aux administrateurs, action
    requise par défaut, ordre. Jamais supprimées : on retire par « Active » décoché (une catégorie retirée reste lisible
    sur les restrictions passées). Chaque modification est journalisée (`SETTINGS_CHANGED`, ancienne et nouvelle valeur)."""

    list_display = ('code', 'label', 'default_required_action', 'position', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'label')
    ordering = ('position', 'code')
    exclude = ('legacy_code',)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return ('code',) if obj is not None else ()  # le code est stable et ne se réutilise jamais

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'default_required_action':
            # Liste fermée des actions requises : une valeur inconnue n'est jamais enregistrée.
            return forms.ChoiceField(
                label="Action requise par défaut", choices=OrganizationRestriction.ACTION_CHOICES,
                initial=OrganizationRestriction.ACTION_CONTACT_SUPPORT,
            )
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        changed = list(form.changed_data)
        if not changed:
            return
        from apps.moderation.services import record_settings_change

        record_settings_change(
            request.user, obj, {name: form.initial.get(name) for name in changed},
            {name: getattr(obj, name, None) for name in changed},
        )

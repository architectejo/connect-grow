"""Back-office : réglages, catalogue (plans, formules de promotion) et lecture seule des écritures financières."""
from django.contrib import admin

from apps.common.admin_mixins import SingletonSettingsAdminMixin
from apps.moderation.services import record_audit, record_settings_change

from . import models


class AuditedAdmin(admin.ModelAdmin):
    """Règle 12 : toute modification d'un réglage, d'un prix ou d'un quota est journalisée."""

    def save_model(self, request, obj, form, change):
        old = {name: form.initial.get(name) for name in form.changed_data}
        super().save_model(request, obj, form, change)
        if change and form.changed_data:
            record_settings_change(request.user, obj, old, {n: form.cleaned_data.get(n) for n in form.changed_data})
        elif not change:
            record_audit(request.user, 'CATALOG_CREATED', target=obj, details=obj._meta.model_name)

    def save_formset(self, request, form, formset, change):
        super().save_formset(request, form, formset, change)
        for item in formset.new_objects:
            record_audit(request.user, 'CATALOG_CREATED', target=item, details=item._meta.model_name)
        for item, fields in formset.changed_objects:
            values = '; '.join(f'{name}={getattr(item, name)!r}' for name in fields)
            record_audit(request.user, 'SETTINGS_CHANGED', target=item, details=f'{item._meta.model_name} : {values}')
        for item in formset.deleted_objects:
            record_audit(request.user, 'CATALOG_DELETED', details=item._meta.model_name)


class DraftOnlyInline(admin.TabularInline):
    """Les prix et quotas d'une version publiée ne se modifient pas (nouvelle version obligatoire)."""

    extra = 0

    def _draft(self, obj):
        return obj is None or obj.status == models.ProductVersion.STATUS_DRAFT

    def has_add_permission(self, request, obj=None):
        return self._draft(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return self._draft(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._draft(obj) and super().has_delete_permission(request, obj)


class ReadOnlyAdmin(admin.ModelAdmin):
    """Écritures financières : consultation seulement (immuables, ajout et suppression interdits)."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(models.PaymentsSettings)
class PaymentsSettingsAdmin(SingletonSettingsAdminMixin, admin.ModelAdmin):
    """Réglages à ligne unique (mixin commun) : ajout seulement si la ligne manque, jamais de suppression, création
    journalisée avec ses valeurs initiales, chaque modification avec l'ancienne et la nouvelle valeur (règle 12)."""


@admin.register(models.PromotionsSettings)
class PromotionsSettingsAdmin(PaymentsSettingsAdmin):
    pass


@admin.register(models.EntitlementsSettings)
class EntitlementsSettingsAdmin(PaymentsSettingsAdmin):
    """Interrupteur `enforce_quotas` : sa bascule est journalisée (`SETTINGS_CHANGED`, ECA-03 §7)."""


@admin.register(models.PurposeSwitch)
class PurposeSwitchAdmin(AuditedAdmin):
    list_display = ('purpose_type', 'enabled')


@admin.register(models.Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = ('public_reference', 'purpose_type', 'total_amount', 'currency', 'status', 'created_at')
    list_filter = ('status', 'purpose_type', 'currency')
    search_fields = ('public_reference', 'provider_reference')


@admin.register(models.Refund)
class RefundAdmin(ReadOnlyAdmin):
    list_display = ('public_reference', 'payment', 'amount', 'currency', 'status')


@admin.register(models.LedgerEntry)
class LedgerEntryAdmin(ReadOnlyAdmin):
    list_display = ('created_at', 'entity_type', 'payment', 'from_status', 'to_status', 'source')


@admin.register(models.ProviderEvent)
class ProviderEventAdmin(ReadOnlyAdmin):
    list_display = ('provider', 'provider_event_id', 'kind', 'outcome', 'created_at')


@admin.register(models.ReconciliationCase)
class ReconciliationCaseAdmin(ReadOnlyAdmin):
    list_display = ('case_type', 'status', 'payment', 'created_at')
    list_filter = ('status', 'case_type')


class VersionCapabilityInline(DraftOnlyInline):
    model = models.ProductVersionCapability


class VersionPriceInline(DraftOnlyInline):
    model = models.ProductPrice


@admin.register(models.Capability)
class CapabilityAdmin(AuditedAdmin):
    list_display = ('code', 'label', 'limit_type', 'is_active')


@admin.register(models.Product)
class ProductAdmin(AuditedAdmin):
    list_display = ('code', 'family', 'is_free', 'is_active', 'is_demo', 'sort_order')


@admin.register(models.ProductVersion)
class ProductVersionAdmin(AuditedAdmin):
    """Une version publiée ou retirée est en lecture seule : tout changement de prix ou de quota crée une version."""

    list_display = ('product', 'version', 'status', 'name', 'period_days')
    inlines = [VersionCapabilityInline, VersionPriceInline]

    def has_change_permission(self, request, obj=None):
        return (obj is None or obj.status == models.ProductVersion.STATUS_DRAFT) and super().has_change_permission(
            request, obj)

    def has_delete_permission(self, request, obj=None):
        return (obj is not None and obj.status == models.ProductVersion.STATUS_DRAFT
                and super().has_delete_permission(request, obj))


@admin.register(models.Purchase)
class PurchaseAdmin(ReadOnlyAdmin):
    list_display = ('created_at', 'product_code', 'holder_type', 'currency', 'price_paid', 'status')


@admin.register(models.Entitlement)
class EntitlementAdmin(ReadOnlyAdmin):
    list_display = ('holder_type', 'holder_id', 'product_version', 'status', 'expires_at')


class PackagePriceInline(admin.TabularInline):
    model = models.PromotionPackagePrice
    extra = 0


@admin.register(models.PromotionPackage)
class PromotionPackageAdmin(AuditedAdmin):
    list_display = ('code', 'name', 'duration_days', 'credit_cost', 'is_active', 'is_demo')
    inlines = [PackagePriceInline]


@admin.register(models.Promotion)
class PromotionAdmin(ReadOnlyAdmin):
    """La suspension passe par l'API du personnel (journalisée) ; l'admin ne modifie pas l'état."""

    list_display = ('created_at', 'target_type', 'package_code', 'funding', 'status', 'ends_at')
    list_filter = ('status', 'funding')


@admin.register(models.PromotionCreditUse)
class PromotionCreditUseAdmin(ReadOnlyAdmin):
    list_display = ('created_at', 'promotion', 'entitlement', 'amount', 'released_at')

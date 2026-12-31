from django import forms
from django.contrib import admin

from apps.moderation.services import record_audit

from . import guards
from .models import Category, City, Commune, ForbiddenItem


class ProtectedCommunesAdminMixin:
    """ECA-08-C : suppression refusée SANS exception (fiche et action groupée), pour que la trace au journal soit
    conservée. La demande de suppression est journalisée dès la page de confirmation, qui n'offre alors aucun
    bouton."""

    refusal_extra = ''

    def communes_of(self, objs):
        raise NotImplementedError

    def get_deleted_objects(self, objs, request):
        deletable, model_count, perms_needed, protected = super().get_deleted_objects(objs, request)
        blocked = guards.blocked_communes(self.communes_of(objs))
        if blocked:
            guards.journal_refusal(request.user, blocked, guards.ACTION_DELETE_REFUSED, self.refusal_extra)
            protected = list(protected) + [
                f"Commune « {commune.name} » : visée par une promotion en cours." for commune in blocked]
        return deletable, model_count, perms_needed, protected


class CommuneAdminForm(forms.ModelForm):
    actor = None  # posé par `CommuneAdmin.get_form`

    def clean(self):
        cleaned = super().clean()
        city = cleaned.get('city')
        # `instance` porte encore la ville enregistrée : elle n'est remplacée qu'après `clean`.
        if not self.instance._state.adding and city is not None and city.pk != self.instance.city_id \
                and guards.blocked_communes([self.instance]):
            guards.journal_refusal(self.actor, [self.instance], guards.ACTION_MOVE_REFUSED,
                                   f'from_city={self.instance.city_id}; to_city={city.pk}')
            self.add_error('city', "Cette commune est visée par une promotion en cours : sa ville ne peut pas changer.")
        return cleaned


@admin.register(City)
class CityAdmin(ProtectedCommunesAdminMixin, admin.ModelAdmin):
    refusal_extra = 'via=city'
    list_display = ('name', 'slug')
    search_fields = ('name',)
    prepopulated_fields = {'slug': ('name',)}

    def communes_of(self, objs):
        return Commune.objects.filter(city_id__in=[city.pk for city in objs])


@admin.register(Commune)
class CommuneAdmin(ProtectedCommunesAdminMixin, admin.ModelAdmin):
    form = CommuneAdminForm
    list_display = ('name', 'city')
    list_filter = ('city',)
    search_fields = ('name',)

    def communes_of(self, objs):
        return list(objs)

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        form.actor = request.user  # classe créée à chaque requête par `modelform_factory`
        return form


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'icon')
    prepopulated_fields = {'slug': ('name',)}  # Génère le slug automatiquement


@admin.register(ForbiddenItem)
class ForbiddenItemAdmin(admin.ModelAdmin):
    """Le référentiel des produits interdits est sensible : toute modification est journalisée."""

    list_display = ('keyword', 'category', 'added_by', 'created_at')
    search_fields = ('keyword',)
    readonly_fields = ('added_by',)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.added_by = request.user
        super().save_model(request, obj, form, change)
        record_audit(
            request.user, 'FORBIDDEN_ITEM_UPDATED' if change else 'FORBIDDEN_ITEM_CREATED',
            target=obj, details=obj.keyword,
        )

    def delete_model(self, request, obj):
        record_audit(request.user, 'FORBIDDEN_ITEM_DELETED', target=obj, details=obj.keyword)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            record_audit(request.user, 'FORBIDDEN_ITEM_DELETED', target=obj, details=obj.keyword)
        super().delete_queryset(request, queryset)

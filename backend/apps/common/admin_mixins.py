"""Briques d'administration communes aux domaines."""
from .singletons import describe_values, is_orphan_row, singleton_row_exists


def record_singleton_created(user, obj):
    """Règle 12 : la création d'une ligne de réglages au back-office est journalisée avec toutes ses valeurs
    initiales (une création aux valeurs par défaut ne laisse sinon aucune trace)."""
    from apps.moderation.services import record_audit

    record_audit(user, 'SETTINGS_CREATED', target=obj, details=f'{obj._meta.model_name} : {describe_values(obj)}')


class SingletonSettingsAdminMixin:
    """Réglages à ligne unique : ni ajout en double, ni suppression ; la création est journalisée avec ses valeurs
    initiales et chaque modification avec l'ancienne et la nouvelle valeur, dans l'`AuditLog` (règles 11 et 12).

    Une ligne orpheline (clé autre que `SINGLETON_ID`, héritée d'avant ECA-03 Q1) reste visible EN LECTURE SEULE
    pour comparaison ; elle se règle par `python manage.py repair_singleton_settings` (`--adopt` / `--discard`).

    `on_settings_changed(request, obj, changed)` est appelé après l'enregistrement, dans la
    transaction de l'admin : un domaine y publie un événement de domaine si nécessaire. La commande de réparation
    l'appelle aussi, avec `request=None`."""

    def has_add_permission(self, request):
        return not singleton_row_exists(self.model) and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return not is_orphan_row(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        changed = list(form.changed_data)
        if not change:
            record_singleton_created(request.user, obj)
        elif changed:
            from apps.moderation.services import record_settings_change

            old = {name: form.initial.get(name) for name in changed}
            new = {name: getattr(obj, name, None) for name in changed}
            record_settings_change(request.user, obj, old, new)
        if changed:
            self.on_settings_changed(request, obj, changed)

    def on_settings_changed(self, request, obj, changed):
        """Point d'extension : rien par défaut."""

"""Briques d'administration communes aux domaines."""
from .singletons import admin_request, describe_values, is_orphan_row, singleton_row_exists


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
    l'appelle aussi, avec `request=None`. Elle applique aussi les droits par champ de l'admin
    (`repair_denied_fields`)."""

    def has_add_permission(self, request):
        """Créer la ligne unique, c'est fixer tous les réglages : permis seulement si elle manque ET que le compte peut
        modifier ce réglage (`has_change_permission`, qui applique la garde des orphelines et les règles propres au
        domaine, ex. séparation des fonctions d'`IdentitySettings`). Le droit `add` n'est ni exigé (le rôle
        Administrateur ne l'a pas) ni suffisant. Aucune ligne n'est créée à l'ouverture d'une page (ECA-03-S, V7)."""
        return not singleton_row_exists(self.model) and self.has_change_permission(request)

    def has_change_permission(self, request, obj=None):
        return not is_orphan_row(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        changed = list(form.changed_data)
        if not change:
            super().save_model(request, obj, form, change)
        elif changed:
            # Seuls les champs modifiés sont écrits : la page ouverte par un autre compte n'annule pas un réglage changé
            # entre-temps (par exemple une coupure des dons).
            obj.save(update_fields=[*changed, 'updated_at'])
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

    def repair_denied_fields(self, user, obj, changed):
        """Champs de `changed` que ce compte ne pourrait pas modifier ici (en lecture seule pour lui) : la commande
        `repair_singleton_settings` refuse alors d'écrire. Mêmes règles qu'au back-office, sans les dupliquer : par
        exemple, `IdentitySettingsAdmin.get_readonly_fields` réserve les seuils de revue de création au détenteur de
        `identity.change_creation_review_settings` (`has_verification_permission`, groupe « Vérification »)."""
        readonly = set(self.get_readonly_fields(admin_request(user), obj))
        return [name for name in changed if name in readonly]

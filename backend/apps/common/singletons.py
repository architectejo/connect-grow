"""Réglages à ligne unique (`SingletonSettingsModel`) : outils communs au back-office et à la réparation.

Avant que `SingletonSettingsModel.save` ne force la clé `SINGLETON_ID` à la création, le bouton « Ajouter » du
back-office créait une ligne de clé aléatoire, jamais lue par `get_solo` (ligne orpheline). Les fonctions de réparation
ci-dessous servent la commande `repair_singleton_settings` ; aucune migration de données n'est écrite dans les autres
modules. Toute écriture est journalisée (règle 12) avec l'origine « commande » (aucun acteur).
"""
import uuid
from dataclasses import dataclass, field
from typing import List, Optional

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from .models import SingletonSettingsModel

REPAIRED, CONFLICT, AMBIGUOUS, ADOPTED, DISCARDED = 'repaired', 'conflict', 'ambiguous', 'adopted', 'discarded'
ORIGIN = 'origine=commande repair_singleton_settings'


class RepairError(Exception):
    """Demande de réparation invalide : modèle inconnu, ligne introuvable ou qui n'est pas une orpheline, valeurs
    refusées par la validation du modèle."""


def singleton_models() -> list:
    """Tous les modèles de réglages à ligne unique installés, triés par étiquette (`app.Modèle`)."""
    return sorted(
        (model for model in django_apps.get_models() if issubclass(model, SingletonSettingsModel)),
        key=lambda model: model._meta.label,
    )


def _editable_fields(model):
    return [f for f in model._meta.concrete_fields if f.editable and not f.primary_key]


def singleton_values(obj) -> dict:
    """Valeurs des champs modifiables d'une ligne de réglages (journal de création ou de réparation)."""
    return {f.name: getattr(obj, f.attname) for f in _editable_fields(type(obj))}


def describe_values(obj) -> str:
    return '; '.join(f'{name}={value!r}' for name, value in singleton_values(obj).items())


def singleton_row_exists(model) -> bool:
    """La ligne `SINGLETON_ID` existe-t-elle ? Une orpheline d'une autre clé ne compte pas."""
    return model.objects.filter(pk=model.SINGLETON_ID).exists()


def is_orphan_row(obj) -> bool:
    """Ligne de réglages déjà en base dont la clé n'est pas `SINGLETON_ID` : jamais modifiable au back-office."""
    return obj is not None and not obj._state.adding and obj.pk != obj.SINGLETON_ID


@dataclass
class SingletonRepair:
    label: str
    outcome: str  # REPAIRED, CONFLICT, AMBIGUOUS, ADOPTED ou DISCARDED
    orphan_ids: List[str] = field(default_factory=list)
    rows: List[tuple] = field(default_factory=list)  # (rôle, clé, valeurs) de chaque ligne concernée
    changes: List[str] = field(default_factory=list)  # adoption : « champ : ancienne -> nouvelle »


def _singleton_row(model):
    return model.objects.filter(pk=model.SINGLETON_ID).first()


def _rows(singleton, orphans) -> list:
    rows = [("ligne unique", str(singleton.pk), describe_values(singleton))] if singleton is not None else []
    return rows + [("orpheline", str(orphan.pk), describe_values(orphan)) for orphan in orphans]


def _orphans(model) -> list:
    return list(model.objects.exclude(pk=model.SINGLETON_ID).order_by('created_at', 'pk'))


def _copy_to_singleton(model, orphan):
    """Recopie l'orpheline à la clé `SINGLETON_ID` (horodatages conservés) puis la supprime. Écriture directe : ni
    `save` ni signal (les valeurs ne changent pas : la ligne effective était jusque-là celle des valeurs par défaut,
    créée à la première lecture)."""
    values = {f.attname: getattr(orphan, f.attname) for f in model._meta.concrete_fields if not f.primary_key}
    model.objects.bulk_create([model(pk=model.SINGLETON_ID, **values)])
    model.objects.filter(pk=model.SINGLETON_ID).update(created_at=orphan.created_at, updated_at=orphan.updated_at)
    model.objects.filter(pk=orphan.pk).delete()


def _repair_model(model, dry_run, record_audit) -> Optional[SingletonRepair]:
    label = model._meta.label
    with transaction.atomic():
        orphans = _orphans(model)
        if not orphans:
            return None
        ids = [str(orphan.pk) for orphan in orphans]
        singleton = _singleton_row(model)
        rows = _rows(singleton, orphans)
        if singleton is not None:
            return SingletonRepair(label, CONFLICT, ids, rows)
        if len(orphans) > 1:
            return SingletonRepair(label, AMBIGUOUS, ids, rows)
        if not dry_run:
            orphan = orphans[0]
            _copy_to_singleton(model, orphan)
            record_audit(
                None, 'SETTINGS_SINGLETON_REPAIRED', target=model.objects.get(pk=model.SINGLETON_ID),
                details=f'{ORIGIN} ; {model._meta.model_name} : ligne orpheline {orphan.pk} recopiée à la clé unique '
                        f'puis supprimée ; {describe_values(orphan)}',
            )
        return SingletonRepair(label, REPAIRED, ids, rows)


def repair_singleton_rows(*, dry_run=False) -> list:
    """Passe automatique, modèle par modèle (une transaction chacun) : ligne `SINGLETON_ID` absente et UNE seule
    orpheline -> recopie puis suppression de l'orpheline, journalisée ; ligne présente et orphelines -> rien n'est
    écrasé (`CONFLICT`, à trancher par `adopt_orphan` ou `discard_orphan`) ; plusieurs orphelines sans ligne -> aucun
    choix arbitraire (`AMBIGUOUS`). Si la ligne unique est créée entre-temps (`get_solo` d'une requête concurrente),
    l'`IntegrityError` classe ce modèle en `CONFLICT` sans arrêter les autres. Idempotent. `dry_run` : rien n'est
    écrit ni journalisé."""
    from apps.moderation.services import record_audit

    report = []
    for model in singleton_models():
        try:
            item = _repair_model(model, dry_run, record_audit)
        except IntegrityError:
            orphans = _orphans(model)
            item = SingletonRepair(model._meta.label, CONFLICT, [str(o.pk) for o in orphans],
                                   _rows(_singleton_row(model), orphans))
        if item is not None:
            report.append(item)
    return report


def load_orphan(label, orphan_id):
    """`(modèle, ligne)` d'une orpheline désignée par `app.Modèle` et sa clé ; `RepairError` sinon."""
    try:
        model = django_apps.get_model(label)
    except (LookupError, ValueError):
        raise RepairError(f"Modèle inconnu : {label}.") from None
    if not issubclass(model, SingletonSettingsModel):
        raise RepairError(f"{label} n'est pas un modèle de réglages à ligne unique.")
    try:
        pk = uuid.UUID(str(orphan_id))
    except ValueError:
        raise RepairError(f"Identifiant invalide : {orphan_id}.") from None
    if pk == model.SINGLETON_ID:
        raise RepairError(f"{label} : {pk} est la ligne unique, pas une orpheline.")
    orphan = model.objects.filter(pk=pk).first()
    if orphan is None:
        raise RepairError(f"{label} : aucune ligne {pk}.")
    return model, orphan


def _settings_admin(model):
    from django.contrib import admin

    return admin.site._registry.get(model)


def adopt_orphan(label, orphan_id, *, dry_run=False) -> SingletonRepair:
    """Recopie les valeurs d'une orpheline dans la ligne unique (créée au besoin) PAR SON `save()` (les crochets du
    modèle s'exécutent, ex. retrait des consentements de `IdentitySettings`), puis appelle le crochet
    `on_settings_changed` de son admin s'il existe (ex. recalcul du classement, sans requête : `request=None`),
    journalise chaque champ « ancienne -> nouvelle » et supprime l'orpheline. Le tout dans une transaction.
    `dry_run` : valeurs comparées et validées, rien n'est écrit ni journalisé."""
    from apps.moderation.services import record_audit

    model, orphan = load_orphan(label, orphan_id)
    with transaction.atomic():
        orphan = model.objects.get(pk=orphan.pk)
        target = _singleton_row(model)
        created = target is None
        if created:
            target = model()
        before = singleton_values(target)
        rows = _rows(None if created else target, [orphan])
        for f in _editable_fields(model):
            setattr(target, f.attname, getattr(orphan, f.attname))
        after = singleton_values(target)
        changed = [name for name, value in after.items() if before[name] != value]
        changes = [f"{name} : {before[name]!r} -> {after[name]!r}" for name in changed]
        item = SingletonRepair(label, ADOPTED, [str(orphan.pk)], rows, changes)
        try:
            target.full_clean()  # aussi en simulation : une adoption impossible se voit avant toute écriture
        except ValidationError as exc:
            raise RepairError(f"{label} : valeurs de l'orpheline refusées par le modèle ({exc.messages}).") from None
        if dry_run:
            return item
        target.save()
        model.objects.filter(pk=orphan.pk).delete()
        record_audit(
            None, 'SETTINGS_ORPHAN_ADOPTED', target=target,
            details=f"{ORIGIN} ; {model._meta.model_name} : ligne orpheline {orphan.pk} adoptée"
                    f"{' (ligne unique créée)' if created else ''} puis supprimée ; "
                    + ('; '.join(changes) if changes else "aucune valeur modifiée"),
        )
        hook = getattr(_settings_admin(model), 'on_settings_changed', None)
        if changed and hook is not None:
            hook(None, target, changed)
    return item


def discard_orphan(label, orphan_id, *, dry_run=False) -> SingletonRepair:
    """Supprime une orpheline (jamais la ligne unique) en journalisant toutes ses valeurs."""
    from apps.moderation.services import record_audit

    model, orphan = load_orphan(label, orphan_id)
    item = SingletonRepair(label, DISCARDED, [str(orphan.pk)], _rows(None, [orphan]))
    if dry_run:
        return item
    with transaction.atomic():
        record_audit(
            None, 'SETTINGS_ORPHAN_DISCARDED', target=orphan,
            details=f'{ORIGIN} ; {model._meta.model_name} : ligne orpheline {orphan.pk} supprimée ; '
                    f'{describe_values(orphan)}',
        )
        model.objects.filter(pk=orphan.pk).delete()
    return item

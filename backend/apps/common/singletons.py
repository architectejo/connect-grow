"""Réglages à ligne unique (`SingletonSettingsModel`) : outils communs au back-office et à la réparation.

Avant que `SingletonSettingsModel.save` ne force la clé `SINGLETON_ID`, le bouton « Ajouter » du back-office créait
une ligne de clé aléatoire, jamais lue par `get_solo` (ligne orpheline). `repair_singleton_rows` répare les bases
existantes (commande `repair_singleton_settings`) ; aucune migration de données n'est écrite dans les autres modules.
"""
from dataclasses import dataclass, field
from typing import List

from django.apps import apps as django_apps
from django.db import transaction

from .models import SingletonSettingsModel

REPAIRED, CONFLICT, AMBIGUOUS = 'repaired', 'conflict', 'ambiguous'


def singleton_models() -> list:
    """Tous les modèles de réglages à ligne unique installés, triés par étiquette (`app.Modèle`)."""
    return sorted(
        (model for model in django_apps.get_models() if issubclass(model, SingletonSettingsModel)),
        key=lambda model: model._meta.label,
    )


def singleton_values(obj) -> dict:
    """Valeurs des champs modifiables d'une ligne de réglages (journal de création ou de réparation)."""
    return {
        f.name: getattr(obj, f.attname) for f in obj._meta.concrete_fields if f.editable and not f.primary_key
    }


def describe_values(obj) -> str:
    return '; '.join(f'{name}={value!r}' for name, value in singleton_values(obj).items())


def singleton_row_exists(model) -> bool:
    """La ligne `SINGLETON_ID` existe-t-elle ? Une orpheline d'une autre clé ne compte pas."""
    return model.objects.filter(pk=model.SINGLETON_ID).exists()


@dataclass
class SingletonRepair:
    label: str
    outcome: str  # REPAIRED, CONFLICT (ligne unique ET orphelines) ou AMBIGUOUS (plusieurs orphelines, pas de ligne)
    orphan_ids: List[str] = field(default_factory=list)


def _copy_to_singleton(model, orphan):
    """Recopie l'orpheline à la clé `SINGLETON_ID` (horodatages conservés) puis la supprime. Écriture directe : ni
    `save` ni signal (les valeurs ne changent pas, aucun effet de bord d'un `save` spécialisé)."""
    values = {f.attname: getattr(orphan, f.attname) for f in model._meta.concrete_fields if not f.primary_key}
    model.objects.bulk_create([model(pk=model.SINGLETON_ID, **values)])
    model.objects.filter(pk=model.SINGLETON_ID).update(created_at=orphan.created_at, updated_at=orphan.updated_at)
    model.objects.filter(pk=orphan.pk).delete()


def repair_singleton_rows(*, dry_run=False) -> list:
    """Pour chaque modèle de réglages : ligne `SINGLETON_ID` absente et UNE seule orpheline -> recopie puis
    suppression de l'orpheline, journalisée (règle 12) ; ligne présente et orphelines -> rien n'est écrasé, signalé
    (`CONFLICT`) ; plusieurs orphelines sans ligne -> aucun choix arbitraire, signalé (`AMBIGUOUS`). Idempotent.
    `dry_run` : rien n'est écrit ni journalisé."""
    from apps.moderation.services import record_audit

    report = []
    for model in singleton_models():
        with transaction.atomic():
            orphans = list(model.objects.exclude(pk=model.SINGLETON_ID).order_by('created_at', 'pk'))
            if not orphans:
                continue
            ids = [str(orphan.pk) for orphan in orphans]
            label = model._meta.label
            if singleton_row_exists(model):
                report.append(SingletonRepair(label, CONFLICT, ids))
                continue
            if len(orphans) > 1:
                report.append(SingletonRepair(label, AMBIGUOUS, ids))
                continue
            report.append(SingletonRepair(label, REPAIRED, ids))
            if dry_run:
                continue
            orphan = orphans[0]
            _copy_to_singleton(model, orphan)
            record_audit(
                None, 'SETTINGS_SINGLETON_REPAIRED', target=model.objects.get(pk=model.SINGLETON_ID),
                details=f'{model._meta.model_name} : ligne orpheline {orphan.pk} recopiée à la clé unique puis '
                        f'supprimée ; {describe_values(orphan)}',
            )
    return report

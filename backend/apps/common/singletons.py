"""Réglages à ligne unique (`SingletonSettingsModel`) : outils communs au back-office et à la réparation.

Avant que `SingletonSettingsModel.save` ne force la clé `SINGLETON_ID` à la création, le bouton « Ajouter » du
back-office créait une ligne de clé aléatoire, jamais lue par `get_solo` (ligne orpheline). Les fonctions de réparation
ci-dessous servent la commande `repair_singleton_settings` ; aucune migration de données n'est écrite dans les autres
modules.

Toute écriture passe par le même chemin que le back-office (ECA-03-S) : validation du modèle (`full_clean`), son
`save()` (ses crochets s'exécutent), le crochet `on_settings_changed` de son admin, et les mêmes droits : un acteur
(`--actor`) du personnel, actif, ayant la permission `change_<modèle>` et le droit de modifier chaque champ changé
(`SingletonSettingsAdminMixin.repair_denied_fields`, ex. seuils de revue de création d'`IdentitySettings` réservés au
groupe « Vérification », ADR 0010 D8). Les changements sensibles (`SENSITIVE_CHANGES`) exigent en plus un accord
explicite (`allow_sensitive`). Chaque écriture est journalisée (règle 12) avec cet acteur (déclaré, non authentifié), le
compte système et la machine (`command_origin`), sans secret (ni e-mail de l'acteur, ni contenu autre que les
valeurs des réglages).
"""
import uuid
from dataclasses import dataclass, field
from typing import List, Optional

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpRequest

from .models import SingletonSettingsModel

REPAIRED, CONFLICT, AMBIGUOUS, INVALID, TARGETED, ADOPTED, DISCARDED = (
    'repaired', 'conflict', 'ambiguous', 'invalid', 'targeted', 'adopted', 'discarded')
ORIGIN = 'origine=commande repair_singleton_settings'


def _any_change(old, new):
    return old != new


def _turned_off(old, new):
    return bool(old) and not new


def _turned_on(old, new):
    return not old and bool(new)


def _lowered(old, new):
    return new < old


def _raised(old, new):
    return new > old


def _zero_off_shortened(old, new):
    """Durée où 0 = illimitée ou désactivée : activation (0 -> N) ou raccourcissement (N -> M, 0 < M < N)."""
    return new != 0 and (old == 0 or new < old)


# Changements sensibles : `(app.Modèle, champ) -> prédicat(ancienne, nouvelle)`. Ils coupent ou rouvrent un flux
# d'argent, retirent une protection, ouvrent un canal ou précisent une donnée personnelle (règle 10), ou avancent une
# purge ou une mesure sur les organisations. La commande les refuse sans `--allow-sensitive` et les affiche en tête de
# la simulation. Tout nouveau réglage de même nature doit être ajouté ici (test `SensitiveChangesTests`).
SENSITIVE_CHANGES = {
    # Interrupteurs d'argent et des quotas : tout changement, dans les deux sens.
    ('payments.PaymentsSettings', 'payments_enabled'): _any_change,
    ('campaigns.CampaignsSettings', 'donations_enabled'): _any_change,
    ('events.EventsSettings', 'ticketing_enabled'): _any_change,
    ('subscriptions.SubscriptionsSettings', 'subscriptions_enabled'): _any_change,
    ('payments.PromotionsSettings', 'promotions_enabled'): _any_change,
    ('payments.PromotionsSettings', 'campaign_promotions_enabled'): _any_change,
    ('payments.EntitlementsSettings', 'enforce_quotas'): _any_change,
    # Protections retirées, canal de données personnelles ouvert.
    ('payments.PaymentsSettings', 'refund_four_eyes'): _turned_off,
    ('identity.IdentitySettings', 'org_phone_channels_enabled'): _turned_on,
    ('identity.IdentitySettings', 'display_name_change_requires_document'): _turned_off,
    ('identity.IdentitySettings', 'staff_step_up_minutes'): _raised,  # seconde authentification valable plus longtemps
    # Précision de la position et seuil d'anonymat (règle 10), comptes « nouveaux » moins longtemps.
    ('geo.GeoSettings', 'provenance_min_count'): _lowered,
    ('geo.GeoSettings', 'grid_km'): _lowered,
    ('geo.GeoSettings', 'distance_step_km'): _lowered,
    ('marketplace.MarketplaceSettings', 'new_account_hours'): _lowered,
    # Révélation des numéros (règle 10) et fenêtre d'acceptation des webhooks : plus permissives.
    ('marketplace.MarketplaceSettings', 'reveal_daily_limit_account'): _raised,
    ('marketplace.MarketplaceSettings', 'reveal_daily_limit_new_account'): _raised,
    ('marketplace.MarketplaceSettings', 'reveal_abuse_threshold'): _raised,
    ('marketplace.MarketplaceSettings', 'reveal_abuse_window_days'): _lowered,
    ('payments.PaymentsSettings', 'webhook_tolerance_seconds'): _raised,
    # Conservations suivies d'une purge, mesures automatiques sur les organisations : avancées.
    ('marketplace.MarketplaceSettings', 'trash_retention_days'): _lowered,  # 0 = purge immédiate
    ('identity.IdentitySettings', 'kyb_file_retention_days'): _zero_off_shortened,  # 0 = illimitée
    ('identity.IdentitySettings', 'invitation_history_days'): _lowered,
    ('visibility.VisibilitySettings', 'unique_view_retention_days'): _lowered,
    ('identity.IdentitySettings', 'dormancy_after_days'): _zero_off_shortened,  # 0 = désactivé
    ('identity.IdentitySettings', 'orphan_restrict_after_days'): _zero_off_shortened,
    ('identity.IdentitySettings', 'orphan_archive_after_days'): _zero_off_shortened,
    ('identity.IdentitySettings', 'closure_delay_days'): _lowered,
    # Base de toutes les URL publiques (liens partagés, canoniques).
    ('marketplace.MarketplaceSettings', 'public_site_url'): _any_change,
}


class RepairError(Exception):
    """Demande de réparation refusée : modèle inconnu, ligne introuvable ou qui n'est pas une orpheline, valeurs
    refusées par la validation du modèle, acteur absent ou sans le droit, changement sensible non autorisé."""


class RejectedValues(RepairError):
    """Valeurs de l'orpheline refusées par la validation du modèle (`full_clean`)."""


class SingletonCreatedMeanwhile(RepairError):
    """La ligne `SINGLETON_ID` a été créée entre la lecture et l'écriture (`get_solo` d'une requête concurrente)."""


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


def has_orphan_rows(model) -> bool:
    """Le modèle a-t-il au moins une ligne orpheline ? (contrôle `common.W001`, modèle par modèle)"""
    return model.objects.exclude(pk=model.SINGLETON_ID).exists()


@dataclass
class SingletonRepair:
    label: str
    outcome: str  # REPAIRED, CONFLICT, AMBIGUOUS, INVALID, TARGETED, ADOPTED ou DISCARDED
    orphan_ids: List[str] = field(default_factory=list)
    rows: List[tuple] = field(default_factory=list)  # (rôle, clé, valeurs) de chaque ligne concernée
    changes: List[str] = field(default_factory=list)  # « champ : ancienne -> nouvelle »
    sensitive: List[str] = field(default_factory=list)  # changements sensibles parmi `changes`
    problems: List[str] = field(default_factory=list)  # INVALID : messages de la validation du modèle


def sensitive_switches(model, before: dict, after: dict) -> List[str]:
    """Changements sensibles (`SENSITIVE_CHANGES`) entre deux jeux de valeurs : « champ : ancienne -> nouvelle »."""
    label = model._meta.label
    return [
        f"{name} : {before.get(name)!r} -> {after.get(name)!r}"
        for (switch_label, name), predicate in SENSITIVE_CHANGES.items()
        if switch_label == label and before.get(name) != after.get(name)
        and predicate(before.get(name), after.get(name))
    ]


def command_origin() -> str:
    """Origine des entrées du journal : la commande, le compte système et la machine qui l'ont lancée. L'acteur
    `--actor` est DÉCLARÉ (aucun mot de passe) : ces deux éléments permettent de recouper la déclaration."""
    import getpass
    import socket

    try:
        system_account = getpass.getuser()
    except Exception:  # noqa: BLE001 - aucune variable d'environnement ni base des comptes : inconnu
        system_account = 'inconnu'
    return f"{ORIGIN} ; compte système={system_account} ; machine={socket.gethostname() or 'inconnue'}"


# --- Acteur et droits -------------------------------------------------------------------------------------------

def resolve_actor(email):
    """Compte qui lance la commande (`--actor`) : il doit exister, être actif et faire partie du personnel. Le message
    d'erreur ne répète pas l'e-mail (donnée personnelle)."""
    normalized = (email or '').strip().lower()  # même forme canonique que `identity.normalize_email`
    actor = get_user_model()._default_manager.filter(email=normalized).first() if normalized else None
    if actor is None:
        raise RepairError("Acteur refusé : aucun compte ne porte cet e-mail.")
    if not actor.is_active:
        raise RepairError("Acteur refusé : le compte est désactivé.")
    if not actor.is_staff:
        raise RepairError("Acteur refusé : le compte ne fait pas partie du personnel.")
    return actor


def _settings_admin(model):
    from django.contrib import admin

    return admin.site._registry.get(model)


def change_permission(model) -> str:
    return f'{model._meta.app_label}.change_{model._meta.model_name}'


def check_actor_may_change(model, actor, obj, changed):
    """`RepairError` si l'acteur ne pourrait pas faire cette modification au back-office : permission
    `change_<modèle>`, puis droit sur chaque champ changé (`repair_denied_fields` de l'admin du modèle)."""
    label, permission = model._meta.label, change_permission(model)
    if not actor.has_perm(permission):
        raise RepairError(f"{label} : l'acteur n'a pas la permission {permission}.")
    hook = getattr(_settings_admin(model), 'repair_denied_fields', None)
    denied = list(hook(actor, obj, list(changed))) if hook is not None and changed else []
    if denied:
        raise RepairError(
            f"{label} : l'acteur n'a pas le droit de modifier {', '.join(sorted(denied))} (mêmes droits qu'au "
            "back-office).")


def admin_request(user) -> HttpRequest:
    """Requête minimale portant le compte, pour interroger les règles de l'admin hors d'une requête HTTP."""
    request = HttpRequest()
    request.user = user
    return request


# --- Écriture des valeurs d'une orpheline dans la ligne unique (`--adopt` et passe automatique) ------------------

def _rows(singleton, orphans) -> list:
    rows = [("ligne unique", str(singleton.pk), describe_values(singleton))] if singleton is not None else []
    return rows + [("orpheline", str(orphan.pk), describe_values(orphan)) for orphan in orphans]


def _singleton_row(model, for_update=False):
    """Ligne unique, ou `None`. `for_update` : relue sous verrou (dans la transaction de l'écriture), pour ne pas
    écraser une modification concurrente ni journaliser une ancienne valeur périmée (sans effet sur SQLite, qui
    sérialise les écritures ; effectif sur MySQL)."""
    rows = model.objects.filter(pk=model.SINGLETON_ID)
    return (rows.select_for_update() if for_update else rows).first()


def _orphans(model) -> list:
    return list(model.objects.exclude(pk=model.SINGLETON_ID).order_by('created_at', 'pk'))


def _transfer(model, orphan, target, *, outcome, audit_action, actor, allow_sensitive, dry_run):
    """Recopie les valeurs de `orphan` dans la ligne unique `target` (`None` : créée à partir des valeurs par défaut,
    qui sont alors les valeurs effectives puisque `get_solo` les créerait à la première lecture), puis supprime
    l'orpheline. Même chemin que le back-office : `full_clean`, droits de l'acteur, changements sensibles, `save()` du
    modèle (ses crochets s'exécutent, ex. retrait des consentements d'`IdentitySettings`), journal « ancienne ->
    nouvelle » avec l'acteur, crochet `on_settings_changed` de l'admin (`request=None`). Validation et droits sont
    aussi vérifiés en simulation (`dry_run`), qui n'écrit ni ne journalise rien."""
    from apps.moderation.services import record_audit

    label = model._meta.label
    created = target is None
    if created:
        target = model()
    before = singleton_values(target)
    rows = _rows(None if created else target, [orphan])
    for f in _editable_fields(model):
        setattr(target, f.attname, getattr(orphan, f.attname))
    after = singleton_values(target)
    changed = [name for name, value in after.items() if before[name] != value]
    item = SingletonRepair(
        label, outcome, [str(orphan.pk)], rows,
        changes=[f"{name} : {before[name]!r} -> {after[name]!r}" for name in changed],
        sensitive=sensitive_switches(model, before, after),
    )
    try:
        target.full_clean()  # aussi en simulation : une écriture impossible se voit avant toute écriture
    except ValidationError as exc:
        raise RejectedValues(f"{label} : valeurs de l'orpheline refusées par le modèle ({exc.messages}).") from None
    if actor is not None:
        check_actor_may_change(model, actor, target, changed)
    if dry_run:
        return item
    if actor is None:
        raise RepairError(f"{label} : écriture refusée sans acteur (--actor).")
    if item.sensitive and not allow_sensitive:
        raise RepairError(
            f"{label} : changement sensible ({'; '.join(item.sensitive)}) refusé sans --allow-sensitive.")
    try:
        with transaction.atomic():
            target.save()
    except IntegrityError:
        raise SingletonCreatedMeanwhile(
            f"{label} : ligne unique créée entre-temps (lecture concurrente) ; rien n'est écrit, relancer la "
            "commande.") from None
    if created:  # la ligne unique prend la date de création de l'orpheline, saisie au back-office
        model.objects.filter(pk=model.SINGLETON_ID).update(created_at=orphan.created_at)
    model.objects.filter(pk=orphan.pk).delete()
    details = [
        f"{command_origin()} ; {model._meta.model_name} : ligne orpheline {orphan.pk} "
        f"{'recopiée à la clé unique' if outcome == REPAIRED else 'adoptée'}"
        f"{' (ligne unique créée)' if created else ''} puis supprimée ; "
        + ('; '.join(item.changes) if item.changes else "aucune valeur modifiée"),
    ]
    if item.sensitive:
        details.append(f"changement sensible autorisé (--allow-sensitive) : {'; '.join(item.sensitive)}")
    record_audit(actor, audit_action, target=target, details=' ; '.join(details))
    hook = getattr(_settings_admin(model), 'on_settings_changed', None)
    if changed and hook is not None:
        hook(None, target, changed)
    return item


# --- Passe automatique ---------------------------------------------------------------------------------------------

def _repair_model(model, *, actor, allow_sensitive, dry_run) -> Optional[SingletonRepair]:
    label = model._meta.label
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
    try:
        with transaction.atomic():  # une ligne unique créée entre-temps n'annule que ce modèle
            # Relues sous verrou dans la transaction de l'écriture : valeurs recopiées et journalisées à jour.
            orphan = model.objects.select_for_update().filter(pk=orphans[0].pk).first()
            if orphan is None:  # supprimée entre-temps : plus rien à réparer
                return None
            if _singleton_row(model, for_update=True) is not None:
                raise SingletonCreatedMeanwhile(label)
            return _transfer(
                model, orphan, None, outcome=REPAIRED, audit_action='SETTINGS_SINGLETON_REPAIRED', actor=actor,
                allow_sensitive=allow_sensitive, dry_run=dry_run)
    except SingletonCreatedMeanwhile:
        orphans = _orphans(model)
        return SingletonRepair(label, CONFLICT, [str(o.pk) for o in orphans], _rows(_singleton_row(model), orphans))
    except RejectedValues as exc:  # droits, acteur, changement sensible : `RepairError` remonte, tout est refusé
        return SingletonRepair(label, INVALID, ids, rows, problems=[str(exc)])


def repair_singleton_rows(*, actor=None, allow_sensitive=False, dry_run=False, skip=()) -> list:
    """Passe automatique, modèle par modèle : ligne `SINGLETON_ID` absente et UNE seule orpheline -> ses valeurs
    deviennent celles de la ligne unique par le même chemin que `--adopt` (`_transfer` : validation, droits de
    l'acteur, changements sensibles, `save()`, crochet de l'admin, journal), puis l'orpheline est supprimée. La
    différence est calculée par rapport aux valeurs par défaut (valeurs effectives tant que la ligne manque).
    Ligne présente et orphelines -> rien n'est écrasé (`CONFLICT`, à trancher par `adopt_orphan` ou
    `discard_orphan`) ; plusieurs orphelines sans ligne -> aucun choix arbitraire (`AMBIGUOUS`) ; valeurs refusées
    par le modèle -> rien n'est écrit (`INVALID`). Si la ligne unique est créée entre-temps (`get_solo` d'une requête
    concurrente), ce modèle passe en `CONFLICT` sans arrêter les autres. Un refus de droits ou un changement sensible
    non autorisé lève `RepairError` (l'appelant annule tout). Idempotent. `dry_run` : rien n'est écrit ni
    journalisé ; l'acteur, s'il est donné, est vérifié.

    `skip` : étiquettes (`app.Modèle`, casse indifférente) visées par `--adopt` / `--discard` dans le même lancement.
    La passe ne les lit, ne les simule ni ne les écrit : elle les signale seulement (`TARGETED`), en simulation comme
    en écriture, pour que `--dry-run` annonce exactement ce que le lancement réel écrira et que ses droits ou
    changements sensibles ne fassent jamais refuser l'action explicite."""
    skipped = {label.lower() for label in skip}
    report = []
    for model in singleton_models():
        if model._meta.label.lower() in skipped:
            report.append(SingletonRepair(model._meta.label, TARGETED))
            continue
        item = _repair_model(model, actor=actor, allow_sensitive=allow_sensitive, dry_run=dry_run)
        if item is not None:
            report.append(item)
    return report


# --- Choix explicites : `--adopt` et `--discard` -------------------------------------------------------------------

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


def adopt_orphan(label, orphan_id, *, actor=None, allow_sensitive=False, dry_run=False) -> SingletonRepair:
    """Recopie les valeurs d'une orpheline dans la ligne unique (créée au besoin) par `_transfer` (validation, droits
    de l'acteur, changements sensibles, `save()` du modèle, crochet de l'admin, journal de chaque champ « ancienne ->
    nouvelle » avec l'acteur), puis supprime l'orpheline ; le tout dans une transaction. Ligne unique créée par une
    lecture concurrente entre la lecture et l'écriture : `SingletonCreatedMeanwhile`, rien n'est écrit.
    `dry_run` : valeurs comparées, validées et droits vérifiés (si l'acteur est donné), rien n'est écrit."""
    model, orphan = load_orphan(label, orphan_id)
    with transaction.atomic():  # relues sous verrou : l'ancienne valeur journalisée est celle qui est écrasée
        pk = orphan.pk
        orphan = model.objects.select_for_update().filter(pk=pk).first()
        if orphan is None:  # supprimée entre la lecture et le verrou
            raise RepairError(f"{label} : aucune ligne {pk} (supprimée entre-temps).")
        return _transfer(
            model, orphan, _singleton_row(model, for_update=True), outcome=ADOPTED,
            audit_action='SETTINGS_ORPHAN_ADOPTED',
            actor=actor, allow_sensitive=allow_sensitive, dry_run=dry_run)


def discard_orphan(label, orphan_id, *, actor=None, allow_sensitive=False, dry_run=False) -> SingletonRepair:
    """Supprime une orpheline (jamais la ligne unique) en journalisant toutes ses valeurs et l'acteur, qui doit avoir
    la permission `change_<modèle>`. Aucune valeur effective ne change (`allow_sensitive` est sans objet)."""
    from apps.moderation.services import record_audit

    model, orphan = load_orphan(label, orphan_id)
    item = SingletonRepair(label, DISCARDED, [str(orphan.pk)], _rows(None, [orphan]))
    if actor is not None:
        check_actor_may_change(model, actor, orphan, [])
    if dry_run:
        return item
    if actor is None:
        raise RepairError(f"{label} : écriture refusée sans acteur (--actor).")
    with transaction.atomic():  # relue sous verrou : les valeurs journalisées sont celles qui sont supprimées
        orphan = model.objects.select_for_update().filter(pk=orphan.pk).first()
        if orphan is None:
            raise RepairError(f"{label} : aucune ligne {item.orphan_ids[0]} (supprimée entre-temps).")
        record_audit(
            actor, 'SETTINGS_ORPHAN_DISCARDED', target=orphan,
            details=f'{command_origin()} ; {model._meta.model_name} : ligne orpheline {orphan.pk} supprimée ; '
                    f'{describe_values(orphan)}',
        )
        model.objects.filter(pk=orphan.pk).delete()
    return item

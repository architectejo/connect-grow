"""Réglages à ligne unique (`SingletonSettingsModel`, `SingletonSettingsAdminMixin`) : jamais de ligne orpheline,
ajout au back-office seulement si la ligne manque et pour qui peut modifier le réglage, création journalisée avec ses
valeurs initiales, réparation des bases existantes (`repair_singleton_settings`) avec un acteur, ses droits et
l'accord explicite des bascules sensibles, contrôle `common.W001` (règles 10, 11, 12 ; ECA-03 Q1 et ECA-03-S)."""
import io
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib import admin as django_admin
from django.contrib.admin.sites import site
from django.contrib.auth.models import Group, Permission
from django.core.checks import Tags, run_checks
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, OperationalError, models, transaction
from django.forms import modelform_factory
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.identity.admin import IdentitySettingsAdmin
from apps.identity.models import ContactConsent, IdentitySettings, Organization, User
from apps.moderation.admin import ModerationSettingsAdmin
from apps.moderation.models import AuditLog, ModerationSettings
from apps.payments.models import EntitlementsSettings, PaymentsSettings
from apps.platform_core.models import OutboxEvent
from apps.visibility.models import RankingSettings

from . import singletons
from .admin_mixins import SingletonSettingsAdminMixin
from .models import OrphanSettingsRowError
from .singletons import SENSITIVE_SWITCHES, singleton_models

SINGLETON = ModerationSettings.SINGLETON_ID


def make_orphan(model, **values):
    """Ligne orpheline écrite comme autrefois : clé aléatoire, sans passer par `save`."""
    row = model(id=uuid.uuid4(), **values)
    model.objects.bulk_create([row])
    return model.objects.get(pk=row.pk)


def permission(label):
    app_label, codename = label.split('.')
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


def staff_member(email, *perms, groups=(), superuser=False, **extra):
    """Compte du personnel, avec des permissions (`app.codename`) et des groupes (`setup_roles`)."""
    factory = User.objects.create_superuser if superuser else User.objects.create_user
    values = {'is_staff': True, **extra} if not superuser else extra
    user = factory(email=email, password='x', full_name='Personnel', **values)
    user.user_permissions.add(*(permission(p) for p in perms))
    user.groups.add(*(Group.objects.get(name=name) for name in groups))
    return User.objects.get(pk=user.pk)  # cache des permissions vidé


def settings_snapshot(*models_):
    return {m._meta.label: list(m.objects.order_by('pk').values()) for m in models_}


class SingletonModelTests(TestCase):
    def setUp(self):
        ModerationSettings.objects.all().delete()

    def test_any_creation_lands_on_the_singleton_row(self):
        row = ModerationSettings(report_processing_target_hours=10)  # clé aléatoire par défaut
        row.save()
        self.assertEqual(row.pk, ModerationSettings.SINGLETON_ID)
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 10)
        self.assertEqual(ModerationSettings.objects.count(), 1)

    def test_a_second_creation_is_refused(self):
        ModerationSettings.get_solo()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ModerationSettings(report_processing_target_hours=5).save()
        self.assertEqual(ModerationSettings.objects.count(), 1)

    def test_updates_still_work(self):
        row = ModerationSettings.get_solo()
        row.fictitious_contact_daily_limit = 7
        row.save()
        self.assertEqual(ModerationSettings.get_solo().fictitious_contact_daily_limit, 7)

    def test_saving_a_loaded_orphan_is_refused_and_writes_nothing(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        orphan.report_processing_target_hours = 99
        with self.assertRaises(OrphanSettingsRowError) as raised:
            orphan.save()
        self.assertIn('repair_singleton_settings', str(raised.exception))
        self.assertEqual(ModerationSettings.objects.get(pk=orphan.pk).report_processing_target_hours, 12)
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)  # jamais écrasée


class SingletonAdminTests(TestCase):
    def setUp(self):
        ModerationSettings.objects.all().delete()
        self.admin = ModerationSettingsAdmin(ModerationSettings, site)
        self.superuser = User.objects.create_superuser(email='settings-admin@example.com', password='x', full_name='A')

    def request(self, user=None):
        request = RequestFactory().post('/admin/')
        request.user = user or self.superuser
        return request

    def form(self, instance=None, **data):
        values = {'report_processing_target_hours': 72, 'fictitious_contact_daily_limit': 20, **data}
        form = modelform_factory(ModerationSettings, fields=list(values))(data=values, instance=instance)
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def test_add_is_offered_only_while_the_row_is_missing(self):
        self.assertTrue(self.admin.has_add_permission(self.request()))
        # Une ligne orpheline (autre clé, écrite sans `save`) ne compte pas : l'ajout créera la bonne ligne.
        ModerationSettings.objects.bulk_create([ModerationSettings()])
        self.assertTrue(self.admin.has_add_permission(self.request()))
        ModerationSettings.get_solo()
        self.assertFalse(self.admin.has_add_permission(self.request()))
        self.assertFalse(self.admin.has_delete_permission(self.request()))

    def test_add_requires_the_change_permission_and_the_add_permission_is_not_enough(self):
        # V7 (ECA-03-S) : créer la ligne, c'est fixer tous les réglages ; le rôle Administrateur n'a pas `add`.
        staff = staff_member('staff@example.com')
        self.assertFalse(self.admin.has_add_permission(self.request(staff)))
        adder = staff_member('adder@example.com', 'moderation.add_moderationsettings')
        self.assertFalse(self.admin.has_add_permission(self.request(adder)))
        changer = staff_member('changer@example.com', 'moderation.change_moderationsettings')
        self.assertTrue(self.admin.has_add_permission(self.request(changer)))

    def test_creation_is_audited_with_every_initial_value(self):
        form = self.form()  # valeurs par défaut : `changed_data` vide, la création doit pourtant laisser une trace
        obj = form.save(commit=False)
        self.admin.save_model(self.request(), obj, form, change=False)
        self.assertEqual(obj.pk, ModerationSettings.SINGLETON_ID)
        entry = AuditLog.objects.get(action='SETTINGS_CREATED')
        self.assertEqual(entry.actor, self.superuser)
        self.assertEqual(entry.target_id, ModerationSettings.SINGLETON_ID)
        self.assertIn('report_processing_target_hours=72', entry.details)
        self.assertIn('fictitious_contact_daily_limit=20', entry.details)
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_CHANGED').exists())

    def test_change_is_audited_with_old_and_new_values(self):
        row = ModerationSettings.get_solo()
        form = self.form(instance=row, fictitious_contact_daily_limit=9)
        self.admin.save_model(self.request(), form.save(commit=False), form, change=True)
        details = AuditLog.objects.get(action='SETTINGS_CHANGED').details
        self.assertIn('fictitious_contact_daily_limit : 20 -> 9', details)
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_CREATED').exists())

    def test_an_orphan_stays_visible_but_read_only(self):
        singleton = ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        self.assertTrue(self.admin.has_change_permission(self.request(), singleton))
        self.assertFalse(self.admin.has_change_permission(self.request(), orphan))
        self.assertTrue(self.admin.has_view_permission(self.request(), orphan))
        self.client.force_login(self.superuser)
        response = self.client.get(f'/admin/moderation/moderationsettings/{orphan.pk}/change/')
        self.assertEqual(response.status_code, 200)  # consultable pour comparer avant de trancher
        self.assertNotContains(response, 'name="report_processing_target_hours"')

    def test_posting_a_change_on_an_orphan_changes_neither_row(self):
        ModerationSettings.objects.create(report_processing_target_hours=48, fictitious_contact_daily_limit=5)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12, fictitious_contact_daily_limit=3)
        self.client.force_login(self.superuser)
        response = self.client.post(f'/admin/moderation/moderationsettings/{orphan.pk}/change/', {
            'report_processing_target_hours': 99, 'fictitious_contact_daily_limit': 9})
        self.assertEqual(response.status_code, 403)
        rows = dict(ModerationSettings.objects.values_list('pk', 'report_processing_target_hours'))
        self.assertEqual(rows, {SINGLETON: 48, orphan.pk: 12})
        self.assertEqual(ModerationSettings.get_solo().fictitious_contact_daily_limit, 5)
        self.assertFalse(AuditLog.objects.filter(action__startswith='SETTINGS_').exists())


class EverySettingsAdminTests(TestCase):
    """V6 et V7 (ECA-03-S), pour TOUS les modèles de `singleton_models()`."""

    def test_every_settings_model_has_an_admin_built_on_the_mixin(self):
        models_ = singleton_models()
        self.assertGreaterEqual(len(models_), 18)
        for model in models_:
            with self.subTest(model=model._meta.label):
                model_admin = django_admin.site._registry.get(model)
                self.assertIsNotNone(model_admin, "réglage absent du back-office")
                self.assertIsInstance(model_admin, SingletonSettingsAdminMixin)

    def test_a_staff_member_without_rights_cannot_open_the_add_page_and_nothing_is_written(self):
        staff = staff_member('sans-droit@example.com')
        self.client.force_login(staff)
        for model in singleton_models():
            label = model._meta.label
            with self.subTest(model=label):
                model.objects.all().delete()  # table vide : l'ajout serait offert à qui en a le droit
                url = reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_add')
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {'_save': 'Enregistrer'}).status_code, 403)
                self.assertFalse(model.objects.exists())  # pas d'écriture, ni sur GET ni sur POST
        self.assertFalse(AuditLog.objects.filter(action__startswith='SETTINGS_').exists())

    def test_an_administrator_with_the_change_right_creates_the_row_and_it_is_audited(self):
        call_command('setup_roles', verbosity=0)
        administrator = staff_member('administrateur@example.com', groups=['Administrateur'])
        self.assertFalse(administrator.has_perm('moderation.add_moderationsettings'))  # le rôle n'a pas `add`
        ModerationSettings.objects.all().delete()
        self.client.force_login(administrator)
        url = reverse('admin:moderation_moderationsettings_add')
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertFalse(ModerationSettings.objects.exists())  # ouvrir la page n'écrit rien
        response = self.client.post(url, {
            'report_processing_target_hours': 48, 'fictitious_contact_daily_limit': 20, '_save': 'Enregistrer'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', 'report_processing_target_hours')),
                         [(SINGLETON, 48)])
        entry = AuditLog.objects.get(action='SETTINGS_CREATED')
        self.assertEqual((entry.actor, entry.target_id), (administrator, SINGLETON))
        self.assertIn('report_processing_target_hours=48', entry.details)
        self.assertEqual(self.client.get(url).status_code, 403)  # la ligne existe : plus d'ajout


class IdentitySettingsOrphanAdminTests(TestCase):
    """`IdentitySettingsAdmin` a sa propre règle de modification (séparation des fonctions, ADR 0010 D8) : une
    orpheline y reste aussi en lecture seule, sans rien changer à la séparation pour la ligne unique."""

    def setUp(self):
        call_command('setup_roles', verbosity=0)
        self.admin = IdentitySettingsAdmin(IdentitySettings, site)
        self.singleton = IdentitySettings.get_solo()
        self.orphan = make_orphan(IdentitySettings)

    def member_of(self, group, email):
        return staff_member(email, groups=[group])

    def request(self, user):
        request = RequestFactory().get('/admin/')
        request.user = user
        return request

    def test_separation_of_functions_still_holds_and_orphans_are_read_only(self):
        for group, email in (('Vérification', 'verif@example.com'), ('Administrateur', 'adm@example.com')):
            request = self.request(self.member_of(group, email))
            with self.subTest(group=group):
                self.assertTrue(self.admin.has_change_permission(request))
                self.assertTrue(self.admin.has_change_permission(request, self.singleton))
                self.assertFalse(self.admin.has_change_permission(request, self.orphan))
        moderator = self.request(self.member_of('Modérateur', 'mod@example.com'))
        self.assertFalse(self.admin.has_change_permission(moderator, self.singleton))
        review = set(self.admin.get_readonly_fields(self.request(User.objects.get(email='verif@example.com'))))
        self.assertFalse(review & set(IdentitySettings.CREATION_REVIEW_FIELDS))

    def test_posting_on_an_orphan_is_refused(self):
        user = self.member_of('Vérification', 'verif-post@example.com')
        threshold = self.orphan.org_creation_review_threshold
        self.client.force_login(user)
        response = self.client.post(f'/admin/identity/identitysettings/{self.orphan.pk}/change/', {
            'org_creation_review_threshold': threshold + 1})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(IdentitySettings.objects.get(pk=self.orphan.pk).org_creation_review_threshold, threshold)
        self.assertEqual(IdentitySettings.get_solo().org_creation_review_threshold,
                         self.singleton.org_creation_review_threshold)


class CommandTestCase(TestCase):
    ACTOR = 'reparateur@example.com'

    def setUp(self):
        ModerationSettings.objects.all().delete()
        self.actor = staff_member(self.ACTOR, superuser=True)

    def run_command(self, *args, actor=True):
        out = io.StringIO()
        if actor and '--dry-run' not in args:
            args = ('--actor', self.ACTOR, *args)
        call_command('repair_singleton_settings', *args, stdout=out, no_color=True)
        return out.getvalue()


class RepairSingletonSettingsTests(CommandTestCase):
    """Bases existantes : lignes créées par « Ajouter » avant que `save` ne force la clé (UUID aléatoire)."""

    def orphan(self, **values):
        return make_orphan(ModerationSettings, **values)

    def test_every_settings_model_is_covered(self):
        labels = {model._meta.label for model in singleton_models()}
        self.assertTrue({'moderation.ModerationSettings', 'payments.EntitlementsSettings',
                         'identity.IdentitySettings', 'marketplace.MarketplaceSettings'} <= labels)

    def test_a_single_orphan_is_copied_to_the_singleton_then_deleted_and_audited(self):
        orphan = self.orphan(report_processing_target_hours=12, fictitious_contact_daily_limit=3)
        created = timezone.now() - timedelta(days=30)
        ModerationSettings.objects.filter(pk=orphan.pk).update(created_at=created)
        output = self.run_command()
        self.assertIn('moderation.ModerationSettings : réparé', output)
        self.assertIn('report_processing_target_hours : 72 -> 12', output)  # différence avec les valeurs par défaut
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)),
                         [ModerationSettings.SINGLETON_ID])
        row = ModerationSettings.get_solo()
        self.assertEqual((row.report_processing_target_hours, row.fictitious_contact_daily_limit), (12, 3))
        self.assertEqual(row.created_at, created)  # horodatage d'origine conservé
        entry = AuditLog.objects.get(action='SETTINGS_SINGLETON_REPAIRED')
        self.assertEqual(entry.actor, self.actor)
        self.assertTrue(entry.details.startswith('origine=commande repair_singleton_settings'))
        self.assertEqual(entry.target_id, ModerationSettings.SINGLETON_ID)
        self.assertIn(str(orphan.pk), entry.details)
        self.assertIn('report_processing_target_hours : 72 -> 12', entry.details)
        self.assertIn('fictitious_contact_daily_limit : 20 -> 3', entry.details)
        self.assertNotIn(self.ACTOR, entry.details)  # l'acteur est la clé étrangère, jamais son e-mail

    def test_it_is_idempotent(self):
        self.orphan(report_processing_target_hours=12)
        self.run_command()
        self.assertIn('Aucune ligne de réglages orpheline', self.run_command())
        self.assertEqual(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').count(), 1)

    def test_dry_run_writes_nothing(self):
        orphan = self.orphan(report_processing_target_hours=12)
        output = self.run_command('--dry-run')
        self.assertIn('serait réparé', output)
        self.assertIn('simulation', output)
        self.assertIn(f'orpheline {orphan.pk} : report_processing_target_hours=12', output)  # valeurs affichées
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)), [orphan.pk])
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').exists())

    def test_when_both_exist_nothing_is_overwritten_and_both_are_listed(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = self.orphan(report_processing_target_hours=12)
        output = self.run_command()
        self.assertIn('moderation.ModerationSettings : ligne unique présente', output)
        self.assertIn(f'ligne unique {SINGLETON} : report_processing_target_hours=48', output)
        self.assertIn(f'orpheline {orphan.pk} : report_processing_target_hours=12', output)
        self.assertIn(f'--adopt moderation.ModerationSettings={orphan.pk}', output)
        self.assertIn(f'--discard moderation.ModerationSettings={orphan.pk}', output)
        self.assertIn('ligne unique présente', self.run_command('--dry-run'))  # aussi en simulation
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').exists())

    def test_several_orphans_without_singleton_are_never_chosen_arbitrarily(self):
        first, second = self.orphan(report_processing_target_hours=12), self.orphan(report_processing_target_hours=24)
        output = self.run_command()
        self.assertIn('plusieurs lignes orphelines', output)
        self.assertIn(f'orpheline {first.pk} : report_processing_target_hours=12', output)
        self.assertIn(f'orpheline {second.pk} : report_processing_target_hours=24', output)
        self.assertEqual(set(ModerationSettings.objects.values_list('pk', flat=True)), {first.pk, second.pk})
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').exists())

    def test_an_integrity_error_marks_the_model_in_conflict_without_stopping_the_others(self):
        # Course : `get_solo()` d'une requête crée la ligne unique entre la lecture et l'écriture.
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = self.orphan(report_processing_target_hours=12)
        EntitlementsSettings.objects.all().delete()
        make_orphan(EntitlementsSettings, enforce_quotas=False)  # traité APRÈS la modération (ordre des étiquettes)
        real, raced = singletons._singleton_row, []

        def racing(model):
            if model is ModerationSettings and not raced:
                raced.append(model)
                return None  # la ligne unique n'était pas encore là à la lecture
            return real(model)

        with mock.patch.object(singletons, '_singleton_row', side_effect=racing), transaction.atomic():
            report = {item.label: item for item in singletons.repair_singleton_rows(
                actor=self.actor, allow_sensitive=True)}
        self.assertEqual(raced, [ModerationSettings])
        self.assertEqual(report['moderation.ModerationSettings'].outcome, singletons.CONFLICT)
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertEqual(report['payments.EntitlementsSettings'].outcome, singletons.REPAIRED)
        self.assertFalse(EntitlementsSettings.get_solo().enforce_quotas)


class AutomaticPassSameWayAsAdoptTests(CommandTestCase):
    """V3 (ECA-03-S) : la passe automatique passe par le chemin de `--adopt` (validation, `save()`, crochet de
    l'admin, différence avec les valeurs par défaut, droits de l'acteur, bascules sensibles)."""

    def setUp(self):
        super().setUp()
        RankingSettings.objects.all().delete()

    def test_validation_save_and_the_admin_hook_run(self):
        make_orphan(RankingSettings, weight_views=2.5)
        original_save, original_clean = RankingSettings.save, RankingSettings.full_clean
        with mock.patch.object(RankingSettings, 'save', autospec=True, side_effect=original_save) as save, \
                mock.patch.object(RankingSettings, 'full_clean', autospec=True, side_effect=original_clean) as clean:
            output = self.run_command()
        save.assert_called_once()
        self.assertTrue(clean.called)
        self.assertIn('visibility.RankingSettings : réparé', output)
        self.assertEqual(RankingSettings.get_solo().weight_views, 2.5)
        event = OutboxEvent.objects.get(event_type='visibility.ranking_settings_changed')
        self.assertEqual(event.payload, {'changed': ['weight_views']})  # recalcul du classement déclenché
        entry = AuditLog.objects.get(action='SETTINGS_SINGLETON_REPAIRED')
        self.assertEqual(entry.actor, self.actor)
        self.assertIn('weight_views : 1.0 -> 2.5', entry.details)

    def test_values_refused_by_the_model_are_reported_and_the_others_are_repaired(self):
        invalid = make_orphan(ModerationSettings, report_processing_target_hours=9999)  # au-delà de 720
        make_orphan(RankingSettings, weight_views=2.5)
        output = self.run_command()
        self.assertIn('moderation.ModerationSettings : valeurs de l\'orpheline refusées par le modèle', output)
        self.assertIn(f'--discard moderation.ModerationSettings={invalid.pk}', output)
        self.assertNotIn(f'--adopt moderation.ModerationSettings={invalid.pk}', output)
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)), [invalid.pk])
        self.assertEqual(RankingSettings.get_solo().weight_views, 2.5)
        self.assertIn('1 réglage(s) réparé(s), 1 cas à trancher', output)

    def test_a_sensitive_switch_versus_the_defaults_needs_the_explicit_option(self):
        EntitlementsSettings.objects.all().delete()
        orphan = make_orphan(EntitlementsSettings, enforce_quotas=False)  # par défaut : vrai
        output = self.run_command('--dry-run')
        self.assertIn('BASCULES SENSIBLES (refusées sans --allow-sensitive)', output)
        self.assertIn('payments.EntitlementsSettings : enforce_quotas : True -> False', output)
        with self.assertRaises(CommandError) as raised:
            self.run_command()
        self.assertIn('--allow-sensitive', str(raised.exception))
        self.assertEqual(list(EntitlementsSettings.objects.values_list('pk', flat=True)), [orphan.pk])
        self.assertFalse(AuditLog.objects.exists())
        self.run_command('--allow-sensitive')
        self.assertFalse(EntitlementsSettings.get_solo().enforce_quotas)
        self.assertIn('bascule sensible autorisée (--allow-sensitive) : enforce_quotas : True -> False',
                      AuditLog.objects.get(action='SETTINGS_SINGLETON_REPAIRED').details)

    def test_the_actor_needs_the_change_right_on_each_repaired_model(self):
        make_orphan(RankingSettings, weight_views=2.5)
        make_orphan(ModerationSettings, report_processing_target_hours=12)
        staff_member('classement@example.com', 'visibility.change_rankingsettings')
        with self.assertRaises(CommandError) as raised:
            self.run_command('--actor', 'classement@example.com', actor=False)
        self.assertIn('moderation.change_moderationsettings', str(raised.exception))
        self.assertFalse(RankingSettings.objects.filter(pk=RankingSettings.SINGLETON_ID).exists())  # tout ou rien
        self.assertFalse(AuditLog.objects.exists())
        self.assertFalse(OutboxEvent.objects.filter(event_type='visibility.ranking_settings_changed').exists())


class ActorTests(CommandTestCase):
    """V1 (ECA-03-S) : toute écriture exige un acteur du personnel, actif, avec le droit de modifier le réglage."""

    LABEL = 'moderation.ModerationSettings'

    def setUp(self):
        super().setUp()
        ModerationSettings.objects.create(report_processing_target_hours=48)
        self.orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        RankingSettings.objects.all().delete()
        make_orphan(RankingSettings, weight_views=2.5)  # cas de la passe automatique

    def assert_nothing_written(self):
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=self.orphan.pk).exists())
        self.assertFalse(RankingSettings.objects.filter(pk=RankingSettings.SINGLETON_ID).exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_without_actor_every_write_is_refused(self):
        for args in ((), ('--adopt', f'{self.LABEL}={self.orphan.pk}'), ('--discard', f'{self.LABEL}={self.orphan.pk}'),
                     ('--allow-sensitive',)):
            with self.subTest(args=args), self.assertRaises(CommandError) as raised:
                self.run_command(*args, actor=False)
            self.assertIn('--actor', str(raised.exception))
        self.assert_nothing_written()

    def test_dry_run_needs_no_actor_and_never_writes(self):
        for args in (('--dry-run',), ('--dry-run', '--adopt', f'{self.LABEL}={self.orphan.pk}'),
                     ('--dry-run', '--actor', self.ACTOR, '--allow-sensitive', '--discard',
                      f'{self.LABEL}={self.orphan.pk}')):
            with self.subTest(args=args):
                self.run_command(*args, actor=False)
        self.assert_nothing_written()

    def test_unknown_inactive_or_non_staff_accounts_are_refused_without_echoing_the_email(self):
        staff_member('inactif@example.com', 'moderation.change_moderationsettings', is_active=False)
        User.objects.create_user(email='client@example.com', password='x', full_name='Client')
        for email, reason in (('inconnu@example.com', 'aucun compte'), ('inactif@example.com', 'désactivé'),
                              ('client@example.com', 'personnel')):
            with self.subTest(email=email), self.assertRaises(CommandError) as raised:
                self.run_command('--actor', email, '--adopt', f'{self.LABEL}={self.orphan.pk}', actor=False)
            self.assertIn(reason, str(raised.exception))
            self.assertNotIn(email, str(raised.exception))
        self.assert_nothing_written()

    def test_a_staff_member_without_the_change_permission_is_refused(self):
        staff_member('lecteur@example.com', 'moderation.view_moderationsettings', 'moderation.add_moderationsettings',
                     'visibility.change_rankingsettings')
        for args in (('--adopt', f'{self.LABEL}={self.orphan.pk}'), ('--discard', f'{self.LABEL}={self.orphan.pk}')):
            with self.subTest(args=args), self.assertRaises(CommandError) as raised:
                self.run_command('--actor', 'lecteur@example.com', *args, actor=False)
            self.assertIn('moderation.change_moderationsettings', str(raised.exception))
        with self.assertRaises(CommandError):  # aussi en simulation, si l'acteur est donné
            self.run_command('--dry-run', '--actor', 'lecteur@example.com', '--discard',
                             f'{self.LABEL}={self.orphan.pk}', actor=False)
        self.assert_nothing_written()

    def test_a_staff_member_with_the_change_permission_is_the_actor_of_every_entry(self):
        actor = staff_member('Moderation.Lead@Example.com', 'moderation.change_moderationsettings',
                             'visibility.change_rankingsettings')
        self.run_command('--actor', ' MODERATION.lead@example.com ', '--discard', f'{self.LABEL}={self.orphan.pk}',
                         actor=False)  # casse et espaces : même forme canonique que l'inscription
        entries = AuditLog.objects.filter(action__startswith='SETTINGS_')
        self.assertEqual(set(entries.values_list('action', flat=True)),
                         {'SETTINGS_ORPHAN_DISCARDED', 'SETTINGS_SINGLETON_REPAIRED'})
        self.assertTrue(all(entry.actor_id == actor.pk for entry in entries))
        self.assertTrue(all(actor.email not in entry.details for entry in entries))


class AdoptAndDiscardTests(CommandTestCase):
    """`--adopt` / `--discard` : trancher explicitement un cas `CONFLICT` ou `AMBIGUOUS`."""

    LABEL = 'moderation.ModerationSettings'

    def test_adopt_copies_the_orphan_through_save_audits_each_field_then_deletes_it(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12, fictitious_contact_daily_limit=3)
        original_save = ModerationSettings.save
        with mock.patch.object(ModerationSettings, 'save', autospec=True, side_effect=original_save) as save:
            output = self.run_command('--adopt', f'{self.LABEL}={orphan.pk}')
        save.assert_called_once()  # par le `save()` du modèle : ses crochets s'exécutent
        self.assertIn('adoptée', output)
        self.assertIn('report_processing_target_hours : 48 -> 12', output)
        self.assertIn('Aucune ligne de réglages orpheline', output)
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)), [SINGLETON])
        row = ModerationSettings.get_solo()
        self.assertEqual((row.report_processing_target_hours, row.fictitious_contact_daily_limit), (12, 3))
        entry = AuditLog.objects.get(action='SETTINGS_ORPHAN_ADOPTED')
        self.assertEqual(entry.actor, self.actor)
        self.assertEqual(entry.target_id, SINGLETON)
        self.assertTrue(entry.details.startswith('origine=commande repair_singleton_settings'))
        self.assertIn(str(orphan.pk), entry.details)
        self.assertIn('report_processing_target_hours : 48 -> 12', entry.details)
        self.assertIn('fictitious_contact_daily_limit : 20 -> 3', entry.details)

    def test_adopt_creates_the_singleton_when_it_is_missing(self):
        first = make_orphan(ModerationSettings, report_processing_target_hours=12)
        second = make_orphan(ModerationSettings, report_processing_target_hours=24)
        output = self.run_command('--adopt', f'{self.LABEL}={first.pk}')
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 12)
        self.assertIn('(ligne unique créée)', AuditLog.objects.get(action='SETTINGS_ORPHAN_ADOPTED').details)
        self.assertIn(f'orpheline {second.pk}', output)  # l'autre reste à trancher : la passe la signale
        self.assertIn('ligne unique présente', output)
        self.assertEqual(set(ModerationSettings.objects.values_list('pk', flat=True)), {SINGLETON, second.pk})

    def test_adopt_refuses_cleanly_when_the_singleton_is_created_meanwhile(self):
        # V2 : `get_solo()` d'une requête crée la ligne unique entre la lecture et `save()`.
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        with mock.patch.object(singletons, '_singleton_row', return_value=None):
            with self.assertRaises(CommandError) as raised:
                self.run_command('--adopt', f'{self.LABEL}={orphan.pk}')
            with self.assertRaises(singletons.SingletonCreatedMeanwhile):
                singletons.adopt_orphan(self.LABEL, orphan.pk, actor=self.actor)
        self.assertIn('créée entre-temps', str(raised.exception))
        self.assertIn('relancer la commande', str(raised.exception))
        self.assertEqual(set(ModerationSettings.objects.values_list('pk', 'report_processing_target_hours')),
                         {(SINGLETON, 48), (orphan.pk, 12)})
        self.assertFalse(AuditLog.objects.exists())

    def test_adopt_calls_the_settings_hook_of_the_admin(self):
        RankingSettings.objects.all().delete()
        RankingSettings.get_solo()
        orphan = make_orphan(RankingSettings, weight_views=2.5)
        self.run_command('--adopt', f'visibility.RankingSettings={orphan.pk}')
        self.assertEqual(RankingSettings.get_solo().weight_views, 2.5)
        event = OutboxEvent.objects.get(event_type='visibility.ranking_settings_changed')
        self.assertEqual(event.payload, {'changed': ['weight_views']})  # recalcul du classement déclenché

    def test_adopt_without_any_change_neither_calls_the_hook_nor_fails(self):
        RankingSettings.objects.all().delete()
        RankingSettings.get_solo()
        orphan = make_orphan(RankingSettings)
        self.run_command('--adopt', f'visibility.RankingSettings={orphan.pk}')
        self.assertFalse(OutboxEvent.objects.filter(event_type='visibility.ranking_settings_changed').exists())
        self.assertIn('aucune valeur modifiée', AuditLog.objects.get(action='SETTINGS_ORPHAN_ADOPTED').details)

    def test_adopt_dry_run_shows_the_changes_and_writes_nothing(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        output = self.run_command('--dry-run', '--adopt', f'{self.LABEL}={orphan.pk}')
        self.assertIn('serait adoptée', output)
        self.assertIn('report_processing_target_hours : 48 -> 12', output)
        self.assertNotIn('BASCULES SENSIBLES', output)
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_adopt_refuses_values_the_model_rejects(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=9999)  # au-delà de 720
        with self.assertRaises(CommandError) as raised:
            self.run_command('--adopt', f'{self.LABEL}={orphan.pk}')
        self.assertIn('refusées par le modèle', str(raised.exception))
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_discard_deletes_the_orphan_and_audits_its_values(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        output = self.run_command('--discard', f'{self.LABEL}={orphan.pk}')
        self.assertIn('supprimée', output)
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)), [SINGLETON])
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        entry = AuditLog.objects.get(action='SETTINGS_ORPHAN_DISCARDED')
        self.assertEqual(entry.actor, self.actor)
        self.assertEqual(entry.target_id, orphan.pk)
        self.assertTrue(entry.details.startswith('origine=commande repair_singleton_settings'))
        self.assertIn('report_processing_target_hours=12', entry.details)

    def test_discard_dry_run_writes_nothing(self):
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        self.assertIn('serait supprimée', self.run_command('--dry-run', '--discard', f'{self.LABEL}={orphan.pk}'))
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_invalid_requests_are_refused_before_any_write(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=12)
        for args in (
            ('--discard', f'{self.LABEL}={SINGLETON}'),  # jamais la ligne unique
            ('--adopt', f'{self.LABEL}={SINGLETON}'),
            ('--discard', f'{self.LABEL}={uuid.uuid4()}'),  # introuvable
            ('--discard', f'moderation.Inconnu={orphan.pk}'),
            ('--discard', f'moderation.Report={orphan.pk}'),  # pas un réglage à ligne unique
            ('--discard', f'{self.LABEL}=pas-une-clé'),
            ('--discard', self.LABEL),
            ('--adopt', f'{self.LABEL}={orphan.pk}', '--discard', f'{self.LABEL}={orphan.pk}'),
            # toutes les demandes sont vérifiées avant la première écriture
            ('--discard', f'{self.LABEL}={orphan.pk}', '--adopt', f'{self.LABEL}={uuid.uuid4()}'),
        ):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self.run_command(*args)
        self.assertEqual(set(ModerationSettings.objects.values_list('pk', flat=True)), {SINGLETON, orphan.pk})
        self.assertFalse(AuditLog.objects.exists())


class SensitiveSwitchTests(CommandTestCase):
    """V1 : bascules sensibles refusées sans `--allow-sensitive`, signalées en tête de la simulation."""

    CASES = (
        (IdentitySettings, 'org_phone_channels_enabled', False, True),  # ouverture des canaux numéro (règle 10)
        (PaymentsSettings, 'refund_four_eyes', True, False),
        (PaymentsSettings, 'payments_enabled', True, False),
        (EntitlementsSettings, 'enforce_quotas', True, False),
    )

    def prepare(self, model, name, before, after):
        model.objects.all().delete()
        model.objects.create(**{name: before})
        return make_orphan(model, **{name: after})

    def test_the_declared_switches_exist_and_are_booleans(self):
        self.assertEqual({(m._meta.label, name) for m, name, _b, _a in self.CASES}, set(SENSITIVE_SWITCHES))
        for (label, name), target in SENSITIVE_SWITCHES.items():
            with self.subTest(switch=(label, name)):
                model = next(m for m in singleton_models() if m._meta.label == label)
                self.assertIsInstance(model._meta.get_field(name), models.BooleanField)
                self.assertIsInstance(target, bool)

    def test_each_switch_is_shown_first_refused_then_allowed_explicitly(self):
        for model, name, before, after in self.CASES:
            label = model._meta.label
            with self.subTest(switch=f'{label}.{name}'):
                orphan = self.prepare(model, name, before, after)
                spec = f'{label}={orphan.pk}'
                adopted = AuditLog.objects.filter(action='SETTINGS_ORPHAN_ADOPTED')
                count = adopted.count()
                lines = self.run_command('--dry-run', '--adopt', spec).splitlines()
                self.assertEqual(lines[0], 'BASCULES SENSIBLES (refusées sans --allow-sensitive) :')  # en tête
                self.assertEqual(lines[1].strip(), f'! {label} : {name} : {before!r} -> {after!r}')
                snapshot = settings_snapshot(model)
                with self.assertRaises(CommandError) as raised:
                    self.run_command('--adopt', spec)
                self.assertIn('--allow-sensitive', str(raised.exception))
                self.assertIn(name, str(raised.exception))
                self.assertEqual(settings_snapshot(model), snapshot)
                self.assertEqual(adopted.count(), count)
                self.run_command('--adopt', spec, '--allow-sensitive')
                self.assertEqual(getattr(model.get_solo(), name), after)
                entry = adopted.order_by('-created_at').first()
                self.assertEqual(adopted.count(), count + 1)
                self.assertEqual((entry.actor, entry.target_id), (self.actor, model.SINGLETON_ID))
                self.assertIn(f'bascule sensible autorisée (--allow-sensitive) : {name} : {before!r} -> {after!r}',
                              entry.details)

    def test_the_safe_direction_needs_no_option(self):
        for model, name, before, after in self.CASES:
            label = model._meta.label
            with self.subTest(switch=f'{label}.{name}'):
                orphan = self.prepare(model, name, after, before)  # on referme, on rétablit la protection
                output = self.run_command('--dry-run', '--adopt', f'{label}={orphan.pk}')
                self.assertNotIn('BASCULES SENSIBLES', output)
                self.run_command('--adopt', f'{label}={orphan.pk}')
                self.assertEqual(getattr(model.get_solo(), name), before)


class IdentitySettingsRepairTests(CommandTestCase):
    """V1 sur `IdentitySettings` : crochet de `save()` (retrait des consentements) et séparation des fonctions des
    seuils de revue de création (ADR 0010 D8 : `identity.change_creation_review_settings`, groupe « Vérification »)."""

    LABEL = 'identity.IdentitySettings'

    def setUp(self):
        super().setUp()
        call_command('setup_roles', verbosity=0)
        IdentitySettings.objects.all().delete()
        self.singleton = IdentitySettings.objects.create(org_phone_channels_enabled=True)
        self.administrator = staff_member('admin-identite@example.com', groups=['Administrateur'])
        self.verifier = staff_member('verification@example.com', groups=['Vérification'])
        self.both = staff_member('admin-et-verif@example.com', groups=['Administrateur', 'Vérification'])

    def adopt(self, actor, orphan, *extra):
        return self.run_command('--actor', actor.email, '--adopt', f'{self.LABEL}={orphan.pk}', *extra, actor=False)

    def test_closing_the_phone_switch_by_adoption_revokes_the_organization_consents(self):
        organization = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
        consents = [ContactConsent.objects.create(
            organization=organization, channel=channel, is_granted=True, text_version='v1', phone_last4='1234',
            granted_at=timezone.now()) for channel in ('CALL', 'WHATSAPP')]
        orphan = make_orphan(IdentitySettings, org_phone_channels_enabled=False)
        self.adopt(self.administrator, orphan)  # fermeture : pas une bascule sensible
        self.assertFalse(IdentitySettings.get_solo().org_phone_channels_enabled)
        for consent in consents:
            consent.refresh_from_db()
            self.assertFalse(consent.is_granted)
            self.assertEqual(consent.revoked_reason, ContactConsent.REVOKED_MODERATION)
        self.assertEqual(AuditLog.objects.filter(action='CONTACT_CHANNEL_CHANGED').count(), 2)
        entry = AuditLog.objects.get(action='SETTINGS_ORPHAN_ADOPTED')
        self.assertEqual(entry.actor, self.administrator)
        self.assertIn('org_phone_channels_enabled : True -> False', entry.details)

    def test_a_creation_review_threshold_needs_the_verification_right(self):
        threshold = self.singleton.org_creation_review_threshold + 1
        orphan = make_orphan(IdentitySettings, org_phone_channels_enabled=True, org_creation_review_threshold=threshold)
        superuser = staff_member('super@example.com', superuser=True)  # pas d'exception : groupe explicite exigé
        for actor in (self.administrator, superuser):
            with self.subTest(actor=actor.email), self.assertRaises(CommandError) as raised:
                self.adopt(actor, orphan)
            self.assertIn('org_creation_review_threshold', str(raised.exception))
        with self.assertRaises(CommandError) as raised:  # le groupe Vérification seul n'a pas `change_identitysettings`
            self.adopt(self.verifier, orphan)
        self.assertIn('identity.change_identitysettings', str(raised.exception))
        self.assertEqual(IdentitySettings.get_solo().org_creation_review_threshold, threshold - 1)
        self.assertTrue(IdentitySettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.filter(action__startswith='SETTINGS_').exists())
        self.adopt(self.both, orphan)
        self.assertEqual(IdentitySettings.get_solo().org_creation_review_threshold, threshold)
        self.assertEqual(AuditLog.objects.get(action='SETTINGS_ORPHAN_ADOPTED').actor, self.both)

    def test_other_identity_settings_need_only_the_administrator_right(self):
        orphan = make_orphan(IdentitySettings, org_phone_channels_enabled=True, invitation_ttl_days=10)
        self.adopt(self.administrator, orphan)
        self.assertEqual(IdentitySettings.get_solo().invitation_ttl_days, 10)


class OrphanRowsCheckTests(TestCase):
    """V5 (ECA-03-S) : `common.W001` signale les réglages qui ont des lignes orphelines."""

    def messages(self, **kwargs):
        return [m for m in run_checks(tags=[Tags.database], **kwargs) if m.id == 'common.W001']

    def test_silent_without_orphans(self):
        self.assertEqual(self.messages(databases=['default']), [])

    def test_lists_every_settings_model_with_orphans_and_points_to_the_dry_run(self):
        make_orphan(ModerationSettings)
        make_orphan(RankingSettings, weight_views=2.5)
        messages = self.messages(databases=['default'])
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].msg, "Réglages avec des lignes orphelines, sans effet : "
                                          "moderation.ModerationSettings, visibility.RankingSettings.")
        self.assertIn('repair_singleton_settings --dry-run', messages[0].hint)
        self.assertFalse(messages[0].is_serious())  # avertissement, jamais bloquant

    def test_silent_without_database_or_before_migrate(self):
        make_orphan(ModerationSettings)
        self.assertEqual(self.messages(), [])  # contrôles de base non demandés
        with mock.patch.object(singletons, 'models_with_orphan_rows', side_effect=OperationalError('no such table')):
            self.assertEqual(self.messages(databases=['default']), [])

"""Réglages à ligne unique (`SingletonSettingsModel`, `SingletonSettingsAdminMixin`) : jamais de ligne orpheline,
ajout au back-office seulement si la ligne manque, création journalisée avec ses valeurs initiales, réparation des
bases existantes (`repair_singleton_settings`) (règles 11, 12)."""
import io
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.admin.sites import site
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.forms import modelform_factory
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.identity.admin import IdentitySettingsAdmin
from apps.identity.models import IdentitySettings, User
from apps.moderation.admin import ModerationSettingsAdmin
from apps.moderation.models import AuditLog, ModerationSettings
from apps.payments.models import EntitlementsSettings
from apps.platform_core.models import OutboxEvent
from apps.visibility.models import RankingSettings

from . import singletons
from .models import OrphanSettingsRowError
from .singletons import singleton_models

SINGLETON = ModerationSettings.SINGLETON_ID


def make_orphan(model, **values):
    """Ligne orpheline écrite comme autrefois : clé aléatoire, sans passer par `save`."""
    row = model(id=uuid.uuid4(), **values)
    model.objects.bulk_create([row])
    return model.objects.get(pk=row.pk)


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

    def test_add_still_requires_the_add_permission(self):
        staff = User.objects.create_user(email='staff@example.com', password='x', full_name='S', is_staff=True)
        self.assertFalse(self.admin.has_add_permission(self.request(staff)))
        staff.user_permissions.add(Permission.objects.get(codename='add_moderationsettings'))
        staff = User.objects.get(pk=staff.pk)  # cache des permissions vidé
        self.assertTrue(self.admin.has_add_permission(self.request(staff)))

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


class IdentitySettingsOrphanAdminTests(TestCase):
    """`IdentitySettingsAdmin` a sa propre règle de modification (séparation des fonctions, ADR 0010 D8) : une
    orpheline y reste aussi en lecture seule, sans rien changer à la séparation pour la ligne unique."""

    def setUp(self):
        call_command('setup_roles', verbosity=0)
        self.admin = IdentitySettingsAdmin(IdentitySettings, site)
        self.singleton = IdentitySettings.get_solo()
        self.orphan = make_orphan(IdentitySettings)

    def member_of(self, group, email):
        user = User.objects.create_user(email=email, password='x', full_name='Personnel', is_staff=True)
        user.groups.add(Group.objects.get(name=group))
        return User.objects.get(pk=user.pk)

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


class RepairSingletonSettingsTests(TestCase):
    """Bases existantes : lignes créées par « Ajouter » avant que `save` ne force la clé (UUID aléatoire)."""

    def setUp(self):
        ModerationSettings.objects.all().delete()

    def orphan(self, **values):
        return make_orphan(ModerationSettings, **values)

    def run_command(self, *args):
        out = io.StringIO()
        call_command('repair_singleton_settings', *args, stdout=out)
        return out.getvalue()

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
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)),
                         [ModerationSettings.SINGLETON_ID])
        row = ModerationSettings.get_solo()
        self.assertEqual((row.report_processing_target_hours, row.fictitious_contact_daily_limit), (12, 3))
        self.assertEqual(row.created_at, created)  # horodatage d'origine conservé
        entry = AuditLog.objects.get(action='SETTINGS_SINGLETON_REPAIRED')
        self.assertIsNone(entry.actor)
        self.assertTrue(entry.details.startswith('origine=commande repair_singleton_settings'))
        self.assertEqual(entry.target_id, ModerationSettings.SINGLETON_ID)
        self.assertIn(str(orphan.pk), entry.details)
        self.assertIn('report_processing_target_hours=12', entry.details)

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
        # Course : `get_solo()` d'une requête crée la ligne unique entre la lecture et la recopie.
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

        with mock.patch.object(singletons, '_singleton_row', side_effect=racing):
            output = self.run_command()
        self.assertIn('moderation.ModerationSettings : ligne unique présente', output)
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertIn('payments.EntitlementsSettings : réparé', output)
        self.assertFalse(EntitlementsSettings.get_solo().enforce_quotas)


class AdoptAndDiscardTests(TestCase):
    """`--adopt` / `--discard` : trancher explicitement un cas `CONFLICT` ou `AMBIGUOUS`."""

    LABEL = 'moderation.ModerationSettings'

    def setUp(self):
        ModerationSettings.objects.all().delete()

    def run_command(self, *args):
        out = io.StringIO()
        call_command('repair_singleton_settings', *args, stdout=out)
        return out.getvalue()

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
        self.assertIsNone(entry.actor)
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
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_adopt_refuses_values_the_model_rejects(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = make_orphan(ModerationSettings, report_processing_target_hours=9999)  # au-delà de 720
        with self.assertRaises(CommandError):
            self.run_command('--adopt', f'{self.LABEL}={orphan.pk}')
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
        self.assertIsNone(entry.actor)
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

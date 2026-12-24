"""Réglages à ligne unique (`SingletonSettingsModel`, `SingletonSettingsAdminMixin`) : jamais de ligne orpheline,
ajout au back-office seulement si la ligne manque, création journalisée avec ses valeurs initiales, réparation des
bases existantes (`repair_singleton_settings`) (règles 11, 12)."""
import io
import uuid
from datetime import timedelta

from django.contrib.admin.sites import site
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.forms import modelform_factory
from django.test import RequestFactory, TestCase
from django.utils import timezone

from apps.identity.models import User
from apps.moderation.admin import ModerationSettingsAdmin
from apps.moderation.models import AuditLog, ModerationSettings

from .singletons import singleton_models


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


class RepairSingletonSettingsTests(TestCase):
    """Bases existantes : lignes créées par « Ajouter » avant que `save` ne force la clé (UUID aléatoire)."""

    def setUp(self):
        ModerationSettings.objects.all().delete()

    def orphan(self, **values):
        """Ligne orpheline écrite comme autrefois : clé aléatoire, sans passer par `save`."""
        row = ModerationSettings(id=uuid.uuid4(), **values)
        ModerationSettings.objects.bulk_create([row])
        return row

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
        self.assertEqual(list(ModerationSettings.objects.values_list('pk', flat=True)), [orphan.pk])
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').exists())

    def test_when_both_exist_nothing_is_overwritten_and_both_are_listed(self):
        ModerationSettings.objects.create(report_processing_target_hours=48)
        orphan = self.orphan(report_processing_target_hours=12)
        output = self.run_command()
        self.assertIn('moderation.ModerationSettings : ligne unique présente', output)
        self.assertIn(str(orphan.pk), output)
        self.assertEqual(ModerationSettings.get_solo().report_processing_target_hours, 48)
        self.assertTrue(ModerationSettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').exists())

    def test_several_orphans_without_singleton_are_never_chosen_arbitrarily(self):
        first, second = self.orphan(report_processing_target_hours=12), self.orphan(report_processing_target_hours=24)
        output = self.run_command()
        self.assertIn('plusieurs lignes orphelines', output)
        self.assertEqual(set(ModerationSettings.objects.values_list('pk', flat=True)), {first.pk, second.pk})
        self.assertFalse(AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED').exists())

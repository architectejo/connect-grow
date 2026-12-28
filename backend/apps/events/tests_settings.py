"""ECA-17c : réglages de la billetterie libellés en français et ouverts aux administrateurs."""
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse

from apps.identity.models import User
from apps.moderation.models import AuditLog

from .models import EventsSettings


class SettingsBackOfficeTests(TestCase):
    def setUp(self):
        call_command('setup_roles', verbosity=0)

    def test_only_administrators_can_change_the_ticketing_settings(self):
        granted = {
            group.name: set(group.permissions.filter(content_type__app_label='events')
                            .exclude(content_type__model='eventcategory').values_list('codename', flat=True))
            for group in Group.objects.all()}
        self.assertEqual(granted.pop('Administrateur'), {'view_eventssettings', 'change_eventssettings'})
        self.assertTrue(granted)
        self.assertFalse(any(granted.values()), granted)
        self.assertTrue(Permission.objects.filter(codename='delete_eventssettings').exists())  # existe, non accordée

    def test_only_administrators_manage_the_event_categories(self):
        granted = {
            group.name: set(group.permissions.filter(content_type__app_label='events',
                                                     content_type__model='eventcategory')
                            .values_list('codename', flat=True))
            for group in Group.objects.all()}
        self.assertEqual(granted.pop('Administrateur'), {
            'view_eventcategory', 'add_eventcategory', 'change_eventcategory', 'delete_eventcategory'})
        self.assertFalse(any(granted.values()), granted)

    def test_an_administrator_changes_a_setting_and_it_is_audited(self):
        staff = User.objects.create_user(email='adm@example.com', password='x', full_name='Admin', is_staff=True)
        staff.groups.add(Group.objects.get(name='Administrateur'))
        self.client.force_login(staff)
        row = EventsSettings.get_solo()
        url = reverse('admin:events_eventssettings_change', args=[row.pk])
        self.assertContains(self.client.get(url), "Plafond par défaut d&#x27;un nouveau type de billets")
        response = self.client.post(url, {**model_to_dict(row), 'max_tickets_per_order': 6})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(EventsSettings.get_solo().max_tickets_per_order, 6)
        self.assertIn('max_tickets_per_order : 10 -> 6',
                      AuditLog.objects.get(action='SETTINGS_CHANGED', actor=staff).details)

    def test_nobody_switches_the_ticketing_off_from_this_page(self):
        """L'interrupteur `ticketing` de `platform_core` exige une seconde authentification : cette page ne le contourne
        pas, même pour un superutilisateur."""
        administrator = User.objects.create_user(email='adm@example.com', password='x', full_name='Admin', is_staff=True)
        administrator.groups.add(Group.objects.get(name='Administrateur'))
        root = User.objects.create_superuser(email='root@example.com', password='x', full_name='Root')
        row = EventsSettings.get_solo()
        url = reverse('admin:events_eventssettings_change', args=[row.pk])
        for staff, limit in ((administrator, 6), (root, 7)):
            with self.subTest(compte=staff.email):
                self.client.force_login(staff)
                page = self.client.get(url)
                self.assertNotIn('ticketing_enabled', page.context['adminform'].form.fields)
                self.assertContains(page, "interrupteur « Billetterie »")
                data = {**model_to_dict(row, exclude=['ticketing_enabled']), 'max_tickets_per_order': limit}
                self.assertEqual(self.client.post(url, {**data, 'ticketing_enabled': ''}).status_code, 302)
                current = EventsSettings.get_solo()
                self.assertEqual((current.ticketing_enabled, current.max_tickets_per_order), (True, limit))
                self.assertNotIn(
                    'ticketing_enabled', AuditLog.objects.get(action='SETTINGS_CHANGED', actor=staff).details)

    def test_every_setting_has_a_french_label(self):
        inherited = {'id', 'created_at', 'updated_at'}
        automatic = [field.name for field in EventsSettings._meta.fields
                     if field.name not in inherited and field.verbose_name == field.name.replace('_', ' ')]
        self.assertEqual(automatic, [])

"""Réglages de localisation au back-office (règles 11 et 12) : `GeoSettingsAdmin` repose sur
`SingletonSettingsAdminMixin` (ligne unique, création et modifications journalisées, aucune suppression)."""
from django.contrib.auth.models import Permission
from django.test import TestCase

from apps.common.admin_mixins import SingletonSettingsAdminMixin
from apps.identity.models import User
from apps.moderation.models import AuditLog

from .admin import GeoSettingsAdmin
from .models import GeoSettings

URL = '/admin/geo/geosettings/'
VALUES = {'default_radius_km': 10.0, 'max_radius_km': 50.0, 'grid_km': 0.5, 'distance_step_km': 0.5,
          'provenance_min_count': 10, 'max_candidates': 2000}


class GeoSettingsAdminTests(TestCase):
    def setUp(self):
        GeoSettings.objects.all().delete()
        self.superuser = User.objects.create_superuser(email='geo-admin@example.com', password='x', full_name='A')
        self.client.force_login(self.superuser)

    def test_the_admin_uses_the_singleton_settings_mixin(self):
        self.assertTrue(issubclass(GeoSettingsAdmin, SingletonSettingsAdminMixin))

    def test_creation_lands_on_the_singleton_is_audited_then_add_is_closed(self):
        response = self.client.post(f'{URL}add/', {**VALUES, 'max_radius_km': 40})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(GeoSettings.objects.values_list('pk', flat=True)), [GeoSettings.SINGLETON_ID])
        entry = AuditLog.objects.get(action='SETTINGS_CREATED')
        self.assertEqual(entry.actor, self.superuser)
        self.assertIn('max_radius_km=40', entry.details)
        self.assertEqual(self.client.get(f'{URL}add/').status_code, 403)  # une seule ligne

    def test_change_is_audited_with_old_and_new_values_and_delete_is_refused(self):
        row = GeoSettings.get_solo()
        response = self.client.post(f'{URL}{row.pk}/change/', {**VALUES, 'max_radius_km': 40})
        self.assertEqual(response.status_code, 302)
        self.assertRegex(AuditLog.objects.get(action='SETTINGS_CHANGED').details, r'max_radius_km : 50(\.0)? -> 40')
        self.assertEqual(self.client.post(f'{URL}{row.pk}/delete/', {'post': 'yes'}).status_code, 403)
        self.assertTrue(GeoSettings.objects.filter(pk=GeoSettings.SINGLETON_ID).exists())

    def test_add_still_requires_the_model_permission(self):
        staff = User.objects.create_user(email='geo-staff@example.com', password='x', full_name='S', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_geosettings'))
        self.client.force_login(staff)
        self.assertEqual(self.client.post(f'{URL}add/', VALUES).status_code, 403)
        self.assertFalse(GeoSettings.objects.exists())

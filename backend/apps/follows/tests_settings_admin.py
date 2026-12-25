"""Réglages du suivi au back-office (règles 11 et 12) : `FollowSettingsAdmin` repose sur
`SingletonSettingsAdminMixin` (ligne unique, création et modifications journalisées, aucune suppression)."""
from django.contrib.auth.models import Permission
from django.test import TestCase

from apps.common.admin_mixins import SingletonSettingsAdminMixin
from apps.identity.models import User
from apps.moderation.models import AuditLog

from .admin import FollowSettingsAdmin
from .models import FollowSettings

URL = '/admin/follows/followsettings/'
VALUES = {'post_max_length': 1000, 'max_posts_per_day': 10, 'notification_window_hours': 24,
          'max_follows_per_account': 500}


class FollowSettingsAdminTests(TestCase):
    def setUp(self):
        FollowSettings.objects.all().delete()
        self.superuser = User.objects.create_superuser(email='follow-admin@example.com', password='x', full_name='A')
        self.client.force_login(self.superuser)

    def test_the_admin_uses_the_singleton_settings_mixin(self):
        self.assertTrue(issubclass(FollowSettingsAdmin, SingletonSettingsAdminMixin))

    def test_creation_lands_on_the_singleton_is_audited_then_add_is_closed(self):
        response = self.client.post(f'{URL}add/', {**VALUES, 'max_posts_per_day': 5})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(FollowSettings.objects.values_list('pk', flat=True)), [FollowSettings.SINGLETON_ID])
        entry = AuditLog.objects.get(action='SETTINGS_CREATED')
        self.assertEqual(entry.actor, self.superuser)
        self.assertIn('max_posts_per_day=5', entry.details)
        self.assertEqual(self.client.get(f'{URL}add/').status_code, 403)  # une seule ligne

    def test_change_is_audited_with_old_and_new_values_and_delete_is_refused(self):
        row = FollowSettings.get_solo()
        response = self.client.post(f'{URL}{row.pk}/change/', {**VALUES, 'max_posts_per_day': 5})
        self.assertEqual(response.status_code, 302)
        self.assertIn('max_posts_per_day : 10 -> 5', AuditLog.objects.get(action='SETTINGS_CHANGED').details)
        self.assertEqual(self.client.post(f'{URL}{row.pk}/delete/', {'post': 'yes'}).status_code, 403)
        self.assertTrue(FollowSettings.objects.filter(pk=FollowSettings.SINGLETON_ID).exists())

    def test_add_still_requires_the_model_permission(self):
        staff = User.objects.create_user(email='follow-staff@example.com', password='x', full_name='S', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_followsettings'))
        self.client.force_login(staff)
        self.assertEqual(self.client.post(f'{URL}add/', VALUES).status_code, 403)
        self.assertFalse(FollowSettings.objects.exists())

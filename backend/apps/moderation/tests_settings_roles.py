"""ECA-17c : le rôle Administrateur règle les campagnes et les emplois ; les interrupteurs sensibles lui restent fermés."""
import json

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse

from apps.campaigns.models import CampaignsSettings
from apps.identity.models import User
from apps.jobs.models import JobSettings

from .models import AuditLog

# Modèle -> (réglage ordinaire, nouvelle valeur, interrupteur réservé au super-administrateur)
CASES = {
    CampaignsSettings: ('max_pending_donations', 7, 'donations_enabled'),
    JobSettings: ('max_applications_per_day', 33, 'screening_questions_enabled'),
}


class SettingsRolesTests(TestCase):
    def setUp(self):
        call_command('setup_roles', verbosity=0)
        self.administrator = User.objects.create_user(
            email='adm@example.com', password='x', full_name='Admin', is_staff=True)
        self.administrator.groups.add(Group.objects.get(name='Administrateur'))
        self.root = User.objects.create_superuser(email='root@example.com', password='x', full_name='Root')

    def url(self, model, row):
        return reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_change', args=[row.pk])

    def payload(self, row, **changes):
        # Une case décochée n'est pas envoyée par le navigateur ; une liste JSON l'est en texte.
        values = {**model_to_dict(row), **changes}
        return {k: json.dumps(v) if isinstance(v, list) else v for k, v in values.items() if v is not False}

    def test_only_the_administrator_role_holds_these_rights(self):
        for model in CASES:
            meta = model._meta
            granted = {g.name: set(g.permissions.filter(
                content_type__app_label=meta.app_label, content_type__model=meta.model_name,
            ).values_list('codename', flat=True)) for g in Group.objects.all()}
            with self.subTest(model=meta.label):
                self.assertEqual(granted.pop('Administrateur'), {f'view_{meta.model_name}', f'change_{meta.model_name}'})
                self.assertFalse(any(granted.values()), granted)

    def test_the_administrator_changes_a_setting_but_not_the_switch(self):
        for model, (field, value, switch) in CASES.items():
            with self.subTest(model=model._meta.label):
                row = model.get_solo()
                before = getattr(row, switch)
                self.client.force_login(self.administrator)
                response = self.client.post(self.url(model, row), self.payload(row, **{field: value, switch: not before}))
                self.assertEqual(response.status_code, 302)
                current = model.get_solo()
                self.assertEqual((getattr(current, field), getattr(current, switch)), (value, before))
                details = AuditLog.objects.filter(action='SETTINGS_CHANGED', actor=self.administrator).latest('created_at').details
                self.assertIn(field, details)
                self.assertNotIn(switch, details)

    def test_the_superuser_still_moves_the_switch(self):
        for model, (_field, _value, switch) in CASES.items():
            with self.subTest(model=model._meta.label):
                row = model.get_solo()
                before = getattr(row, switch)
                self.client.force_login(self.root)
                response = self.client.post(self.url(model, row), self.payload(row, **{switch: not before}))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(getattr(model.get_solo(), switch), not before)

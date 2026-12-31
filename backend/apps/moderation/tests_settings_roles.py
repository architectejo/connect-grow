"""ECA-17c : le rôle Administrateur règle les campagnes et les emplois ; les interrupteurs sensibles lui restent fermés."""
import json
from unittest import mock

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

    def test_the_legal_texts_of_the_jobs_stay_with_the_superuser(self):
        """La version et le texte de consentement vont ensemble ; les termes refusés attendent une validation juridique."""
        row = JobSettings.get_solo()
        attempt = self.payload(row, consent_text='Autre texte', consent_version='x', screening_forbidden_terms='',
                               max_applications_per_day=11)
        self.client.force_login(self.administrator)
        self.assertEqual(self.client.post(self.url(JobSettings, row), attempt).status_code, 302)
        current = JobSettings.get_solo()
        self.assertEqual(current.max_applications_per_day, 11)
        for name in ('consent_text', 'consent_version', 'screening_forbidden_terms'):
            self.assertEqual(getattr(current, name), getattr(row, name))

    def test_a_page_opened_earlier_never_undoes_a_switch(self):
        """Le super-administrateur coupe les dons pendant que l'Administrateur enregistre un autre réglage."""
        row = CampaignsSettings.get_solo()
        validate = CampaignsSettings.clean

        def cut_meanwhile(instance):
            CampaignsSettings.objects.filter(pk=row.pk).update(donations_enabled=False)
            return validate(instance)

        self.client.force_login(self.administrator)
        with mock.patch.object(CampaignsSettings, 'clean', autospec=True, side_effect=cut_meanwhile):
            response = self.client.post(self.url(CampaignsSettings, row), self.payload(row, max_pending_donations=9))
        self.assertEqual(response.status_code, 302)
        current = CampaignsSettings.objects.get(pk=row.pk)
        self.assertEqual((current.max_pending_donations, current.donations_enabled), (9, False))

    def test_amounts_that_would_close_the_donations_are_refused(self):
        row = CampaignsSettings.get_solo()
        self.client.force_login(self.administrator)
        for changes in ({'min_donation_usd': '9999'}, {'max_donation_cdf': '0.01'}, {'suggested_usd': ['abc']},
                        {'suggested_usd': 'abc'}, {'suggested_cdf': ['NaN']}, {'suggested_usd': ['0.10']}):
            with self.subTest(changes=changes):
                values = {k: json.dumps(v) if k.startswith('suggested') else v for k, v in changes.items()}
                response = self.client.post(self.url(CampaignsSettings, row), self.payload(row, **values))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['adminform'].form.errors)

    def test_the_two_pages_are_labelled_in_french(self):
        self.client.force_login(self.administrator)
        for model, label, english in ((CampaignsSettings, "Don minimal (USD)", "Min donation usd"),
                                      (JobSettings, "Taille maximale d&#x27;un CV (Mo)", "Cv max mb")):
            page = self.client.get(self.url(model, model.get_solo()))
            self.assertContains(page, label)
            self.assertNotContains(page, english)

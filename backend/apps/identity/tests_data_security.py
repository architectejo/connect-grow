"""S-DONNÉES-1 : seconde authentification non contournable, motifs OTP publics, droits du bloc `staff` de `/me/`."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.moderation.models import AuditLog

from .models import OtpCode, StaffStepUp, User
from .services import revoke_all_sessions

OLD = '+243810000101'
NEW = '+243810000102'
PASSWORD = 'un-mot-de-passe-solide'


def client_for(user):
    client = APIClient()
    client.force_authenticate(User.objects.get(pk=user.pk))
    return client


class PhoneChangeTests(TestCase):
    def setUp(self):
        cache.clear()
        call_command('setup_roles', verbosity=0)
        self.member = User.objects.create_user(email='m@example.com', password=PASSWORD, full_name='Membre', phone=OLD)
        self.staff = User.objects.create_user(email='s@example.com', password=PASSWORD, full_name='Agent', phone=OLD[:-1] + '9')
        self.staff.groups.add(Group.objects.get(name='Finance'))
        self.staff.is_staff = True
        self.staff.save()

    def patch(self, user, **extra):
        _, code = OtpCode.issue(NEW, OtpCode.PURPOSE_REGISTER)
        return client_for(user).patch(reverse('user_me'), {'phone': NEW, 'otp_code': code, **extra}, format='json')

    def test_change_requires_the_current_password(self):
        for extra in ({}, {'current_password': ''}, {'current_password': 'mauvais-mot-de-passe'}):
            response = self.patch(self.member, **extra)
            self.assertEqual(response.status_code, 400, extra)
            self.assertIn('current_password', response.data)
        self.member.refresh_from_db()
        self.assertEqual(self.member.phone, OLD)

    def test_change_with_the_current_password_works_and_clears_the_step_up(self):
        StaffStepUp.objects.create(user=self.member, expires_at=timezone.now() + timedelta(minutes=5))
        response = self.patch(self.member, current_password=PASSWORD)
        self.assertEqual(response.status_code, 200, response.data)
        self.member.refresh_from_db()
        self.assertEqual(self.member.phone, NEW)
        self.assertFalse(StaffStepUp.objects.filter(user=self.member).exists())

    def test_back_office_accounts_cannot_change_their_phone(self):
        response = self.patch(self.staff, current_password=PASSWORD)
        self.assertEqual(response.status_code, 400)
        self.assertIn('phone', response.data)
        self.staff.refresh_from_db()
        self.assertNotEqual(self.staff.phone, NEW)

    def test_unchanged_phone_needs_no_password(self):
        response = client_for(self.member).patch(reverse('user_me'), {'phone': OLD, 'full_name': 'Nouveau'}, format='json')
        self.assertEqual(response.status_code, 200)

    def test_revoking_sessions_clears_the_step_up(self):
        StaffStepUp.objects.create(user=self.staff, expires_at=timezone.now() + timedelta(minutes=5))
        revoke_all_sessions(self.staff)
        self.assertFalse(StaffStepUp.objects.filter(user=self.staff).exists())

    def test_password_change_clears_the_step_up(self):
        StaffStepUp.objects.create(user=self.staff, expires_at=timezone.now() + timedelta(minutes=5))
        response = client_for(self.staff).post(
            reverse('change_password'), {'old_password': PASSWORD, 'new_password': 'un-autre-mot-de-passe-9'}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(StaffStepUp.objects.filter(user=self.staff).exists())


@mock.patch('apps.identity.views.send_otp_sms')
class PublicOtpPurposeTests(TestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_user(email='m@example.com', password=PASSWORD, full_name='Membre', phone=OLD)

    def test_internal_purposes_are_refused_without_login(self, sms):
        for purpose in ('STAFF_STEP_UP', 'CONTACT_VERIFY', 'INCONNU', ['x'], None):
            response = APIClient().post(reverse('otp_request'), {'phone': OLD, 'purpose': purpose}, format='json')
            self.assertEqual(response.status_code, 400, purpose)
        self.assertFalse(OtpCode.objects.exists())
        sms.assert_not_called()

    def test_public_purposes_still_work(self, sms):
        for purpose in ('PASSWORD_RESET', 'LOGIN'):
            response = APIClient().post(reverse('otp_request'), {'phone': OLD, 'purpose': purpose}, format='json')
            self.assertEqual(response.status_code, 200, purpose)


class StaffBlockTests(TestCase):
    def setUp(self):
        call_command('setup_roles', verbosity=0)

    def block(self, user):
        return client_for(user).get(reverse('user_me')).data['staff']

    def test_block_follows_has_perm(self):
        finance = User.objects.create_user(email='f@example.com', password='x', full_name='F', is_staff=True)
        finance.groups.add(Group.objects.get(name='Finance'))
        staff = self.block(finance)
        self.assertTrue(staff['backoffice']['finance'])
        self.assertFalse(staff['backoffice']['features'])
        # Droit direct sans drapeau is_staff : les vues l'acceptent, le bloc aussi.
        direct = User.objects.create_user(email='d@example.com', password='x', full_name='D')
        direct.user_permissions.add(Permission.objects.get(codename='change_featureflag'))
        self.assertTrue(self.block(direct)['backoffice']['features'])
        plain = User.objects.create_user(email='p@example.com', password='x', full_name='P')
        self.assertFalse(any(self.block(plain)['backoffice'].values()))

"""L1-15 : interrupteurs de fonctionnalités, seconde authentification du personnel, tableau de bord finance."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from unittest import mock
from rest_framework.test import APIClient

from apps.identity.models import IdentitySettings, OtpCode, StaffStepUp, User
from apps.moderation.models import AuditLog
from apps.payments import states
from apps.payments.models import Payment, Refund
from apps.platform_core import features
from apps.platform_core.models import FeatureFlag

PHONE = '+243810000001'


def make_staff(email, group=None, phone=PHONE, perms=()):
    user = User.objects.create_user(email=email, password='x', full_name='Agent', phone=phone)
    if group:
        user.groups.add(Group.objects.get(name=group))
    for codename in perms:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return User.objects.get(pk=user.pk)


class BackofficeBase(TestCase):
    def setUp(self):
        cache.clear()
        call_command('setup_roles', verbosity=0)
        self.admin = make_staff('admin@example.com', 'Administrateur')
        self.finance = make_staff('fin@example.com', 'Finance', phone='+243810000002')
        self.plain = User.objects.create_user(email='plain@example.com', password='x', full_name='Simple')

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(User.objects.get(pk=user.pk))
        return client

    def open_step_up(self, user, minutes=10):
        StaffStepUp.objects.update_or_create(user=user, defaults={'expires_at': timezone.now() + timedelta(minutes=minutes)})


@mock.patch('apps.identity.sms.send_otp_sms')
class StepUpTests(BackofficeBase):
    URL = '/api/v1/backoffice/step-up/'

    def test_anonymous_and_non_staff_are_refused(self, _sms):
        self.assertIn(APIClient().post(self.URL + 'request/').status_code, (401, 403))
        self.assertEqual(self.client_for(self.plain).post(self.URL + 'request/').status_code, 403)
        self.assertEqual(self.client_for(self.plain).get(self.URL).status_code, 403)

    def test_request_without_phone_is_refused(self, _sms):
        user = make_staff('nophone@example.com', 'Finance', phone=None)
        response = self.client_for(user).post(self.URL + 'request/')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'no_phone'))

    def test_full_flow_opens_a_window_and_is_audited(self, _sms):
        client = self.client_for(self.admin)
        self.assertFalse(client.get(self.URL).json()['active'])
        self.assertEqual(client.post(self.URL + 'request/').status_code, 204)
        self.assertEqual(client.post(self.URL + 'request/').status_code, 429)  # renvoi trop rapproché
        otp = OtpCode.objects.get(phone=PHONE, purpose=OtpCode.PURPOSE_STAFF_STEP_UP, is_used=False)
        otp.code_hash = __import__('django.contrib.auth.hashers', fromlist=['x']).make_password('123456')
        otp.save()
        bad = client.post(self.URL + 'confirm/', {'code': '000000'}, format='json')
        self.assertEqual((bad.status_code, bad.json()['code']), (400, 'otp_invalid'))
        good = client.post(self.URL + 'confirm/', {'code': '123456'}, format='json')
        self.assertEqual(good.status_code, 200)
        self.assertTrue(client.get(self.URL).json()['active'])
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertTrue({'STAFF_STEP_UP_OK', 'STAFF_STEP_UP_FAILED'} <= actions)

    def test_window_duration_comes_from_settings(self, _sms):
        settings = IdentitySettings.get_solo()
        settings.staff_step_up_minutes = 3
        settings.save()
        client = self.client_for(self.admin)
        client.post(self.URL + 'request/')
        otp = OtpCode.objects.get(phone=PHONE, is_used=False)
        from django.contrib.auth.hashers import make_password
        otp.code_hash = make_password('654321')
        otp.save()
        client.post(self.URL + 'confirm/', {'code': '654321'}, format='json')
        remaining = StaffStepUp.objects.get(user=self.admin).expires_at - timezone.now()
        self.assertLess(remaining, timedelta(minutes=3, seconds=1))
        self.assertGreater(remaining, timedelta(minutes=2))

    def test_expired_window_is_inactive(self, _sms):
        self.open_step_up(self.admin, minutes=-1)
        self.assertFalse(self.client_for(self.admin).get(self.URL).json()['active'])


class FeatureSwitchTests(BackofficeBase):
    LIST = '/api/v1/backoffice/features/'

    def test_permissions(self):
        self.assertIn(APIClient().get(self.LIST).status_code, (401, 403))
        self.assertEqual(self.client_for(self.plain).get(self.LIST).status_code, 403)
        self.assertEqual(self.client_for(self.finance).get(self.LIST).status_code, 403)
        self.assertEqual(self.client_for(self.admin).get(self.LIST).status_code, 200)
        response = self.client_for(self.plain).patch(self.LIST + 'jobs/', {'enabled': False}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_change_requires_step_up(self):
        client = self.client_for(self.admin)
        response = client.patch(self.LIST + 'jobs/', {'enabled': False}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'second_factor_required'))
        self.assertTrue(features.is_enabled('jobs'))
        self.open_step_up(self.admin, minutes=-1)  # expirée
        self.assertEqual(client.patch(self.LIST + 'jobs/', {'enabled': False}, format='json').status_code, 403)

    def test_change_is_audited_with_old_and_new_value_and_exposed_publicly(self):
        self.open_step_up(self.admin)
        client = self.client_for(self.admin)
        self.assertEqual(client.patch(self.LIST + 'jobs/', {'enabled': False}, format='json').status_code, 200)
        entry = AuditLog.objects.get(action='FEATURE_SWITCH_CHANGED')
        self.assertIn('True', entry.details)
        self.assertIn('False', entry.details)
        self.assertEqual(entry.actor_id, self.admin.pk)
        public = APIClient().get('/api/v1/config/features/').json()['features']
        self.assertIs(public['jobs_enabled'], False)
        self.assertIs(public['events_enabled'], True)
        self.assertIn('exchange_enabled', public)

    def test_invalid_input(self):
        self.open_step_up(self.admin)
        client = self.client_for(self.admin)
        self.assertEqual(client.patch(self.LIST + 'jobs/', {'enabled': 'non'}, format='json').status_code, 400)
        self.assertEqual(client.patch(self.LIST + 'inconnu/', {'enabled': False}, format='json').status_code, 404)

    def test_disabled_feature_refuses_writes_only(self):
        FeatureFlag.objects.create(key='jobs', enabled=False)
        FeatureFlag.objects.create(key='tenders', enabled=False)
        FeatureFlag.objects.create(key='messaging', enabled=False)
        client = self.client_for(self.plain)
        response = client.post('/api/v1/jobs/offers/00000000-0000-0000-0000-000000000001/apply/', {}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_disabled'))
        response = client.post('/api/v1/tenders/00000000-0000-0000-0000-000000000001/submissions/', {}, format='json')
        self.assertEqual(response.json()['code'], 'feature_disabled')
        self.assertEqual(client.post('/api/v1/interactions/messages/', {}, format='json').json()['code'], 'feature_disabled')
        # Lecture toujours possible ; autres fonctions intactes.
        self.assertEqual(client.get('/api/v1/jobs/offers/').status_code, 200)
        other = client.post('/api/v1/events/manage/', {}, format='json')
        self.assertNotEqual(other.json().get('code'), 'feature_disabled')

    def test_messaging_switch_also_governs_contact_from_offer(self):
        contacts = '/api/v1/interactions/contacts/'
        FeatureFlag.objects.create(key='messaging', enabled=False)
        client = self.client_for(self.plain)
        response = client.post(contacts, {}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_disabled'))
        self.assertEqual(client.get(contacts).status_code, 200)  # lecture autorisée
        # Obtenir un numéro n'ouvre pas de conversation : non gouverné par « Messagerie ».
        reveal = client.post(contacts + 'reveal/', {}, format='json')
        self.assertNotEqual(reveal.json().get('code'), 'feature_disabled')
        FeatureFlag.objects.filter(key='messaging').update(enabled=True)
        again = client.post(contacts, {}, format='json')
        self.assertEqual(again.status_code, 400)  # validation, plus de refus de fonctionnalité
        self.assertNotEqual(again.json().get('code'), 'feature_disabled')

    def test_switching_back_on_restores_writes(self):
        FeatureFlag.objects.create(key='events', enabled=False)
        client = self.client_for(self.plain)
        self.assertEqual(client.post('/api/v1/events/manage/', {}, format='json').json()['code'], 'feature_disabled')
        FeatureFlag.objects.filter(key='events').update(enabled=True)
        self.assertNotEqual(client.post('/api/v1/events/manage/', {}, format='json').json().get('code'), 'feature_disabled')

    def test_geolocation_consent_can_still_be_withdrawn(self):
        FeatureFlag.objects.create(key='geolocation', enabled=False)
        client = self.client_for(self.plain)
        self.assertEqual(client.post('/api/v1/geo/consent/', {}, format='json').json()['code'], 'feature_disabled')
        withdrawn = client.delete('/api/v1/geo/consent/')
        self.assertFalse(withdrawn.content and withdrawn.json().get('code') == 'feature_disabled')


class FinanceDashboardTests(BackofficeBase):
    DASH = '/api/v1/backoffice/finance/dashboard/'
    EXPORT = '/api/v1/backoffice/finance/export/'

    def setUp(self):
        super().setUp()
        import uuid
        self.n = 0
        self.ok = self.payment('promotion', states.SUCCESSFUL, '10.00')
        self.payment('plan', states.SUCCESSFUL, '25.00')
        self.payment('plan', states.FAILED, '25.00')
        self.payment('plan', states.RECONCILIATION_REQUIRED, '5.00')
        Refund.objects.create(payment=self.ok, amount=Decimal('4.00'), currency='USD', status=states.R_REQUESTED,
                              reason_code='x', idempotency_key='refund-key-00000001')

    def payment(self, purpose, status, amount):
        import uuid
        self.n += 1
        now = timezone.now()
        return Payment.objects.create(
            idempotency_key=f'k{self.n:08d}', request_fingerprint='f', payer_id=uuid.uuid4(), payer_context_type='personal',
            payer_context_id=uuid.uuid4(), purpose_type=purpose, purpose_id=uuid.uuid4(), item_amount=Decimal(amount),
            total_amount=Decimal(amount), currency='USD', method='MPESA', msisdn_last4='1234', provider='fake',
            status=status, expires_at=now + timedelta(hours=1),
            confirmed_at=now if status == states.SUCCESSFUL else None,
        )

    def test_permissions(self):
        self.assertIn(APIClient().get(self.DASH).status_code, (401, 403))
        self.assertEqual(self.client_for(self.plain).get(self.DASH).status_code, 403)
        self.assertEqual(self.client_for(self.admin).get(self.DASH).status_code, 403)  # pas de droit finance
        self.assertEqual(self.client_for(self.finance).get(self.DASH).status_code, 200)
        self.assertEqual(self.client_for(self.finance).post(self.DASH).status_code, 405)  # lecture seule

    def test_dashboard_content_without_personal_data(self):
        response = self.client_for(self.finance).get(self.DASH)
        body = response.json()
        rows = {(r['purpose_type'], r['currency']): r for r in body['receipts_by_purpose']}
        self.assertEqual(rows[('plan', 'USD')]['total_amount'], '25.00')
        self.assertEqual(rows[('promotion', 'USD')]['count'], 1)
        self.assertEqual(rows[('donation', 'USD')]['count'], 0)
        self.assertEqual(body['payment_statuses']['FAILED'], 1)
        self.assertEqual(body['payment_statuses']['SUCCESSFUL'], 2)
        self.assertEqual(body['refund_statuses']['REQUESTED']['count'], 1)
        self.assertEqual(body['reconciliation']['payments_to_reconcile'], 1)
        text = response.content.decode()
        for forbidden in ('payer', 'msisdn', '1234'):
            self.assertNotIn(forbidden, text)

    def test_invalid_period(self):
        client = self.client_for(self.finance)
        self.assertEqual(client.get(self.DASH + '?from=pas-une-date').status_code, 400)
        self.assertEqual(client.get(self.DASH + '?from=2026-12-10&to=2026-12-01').status_code, 400)
        self.assertEqual(client.get(self.DASH + '?group_by=hour').status_code, 400)

    def test_export_requires_step_up_then_is_audited(self):
        client = self.client_for(self.finance)
        refused = client.get(self.EXPORT)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'second_factor_required'))
        self.assertFalse(AuditLog.objects.filter(action='FINANCE_EXPORT').exists())
        self.open_step_up(self.finance)
        response = client.get(self.EXPORT + '?kind=payments')
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response['Content-Type'])
        text = response.content.decode()
        self.assertIn(self.ok.public_reference, text)
        self.assertNotIn('1234', text)
        self.assertNotIn('msisdn', text)
        self.assertEqual(AuditLog.objects.filter(action='FINANCE_EXPORT', actor=self.finance).count(), 1)
        self.assertEqual(client.get(self.EXPORT + '?kind=refunds').status_code, 200)
        self.assertEqual(client.get(self.EXPORT + '?kind=bidon').status_code, 400)

    def test_export_refused_without_finance_permission(self):
        self.open_step_up(self.admin)
        self.assertEqual(self.client_for(self.admin).get(self.EXPORT).status_code, 403)

    def test_expired_step_up_refuses_export(self):
        self.open_step_up(self.finance, minutes=-1)
        self.assertEqual(self.client_for(self.finance).get(self.EXPORT).json()['code'], 'second_factor_required')

    def test_refund_endpoint_uses_the_step_up(self):
        client = self.client_for(self.finance)
        body = {'payment_id': str(self.ok.pk), 'amount': '1.00', 'reason_code': 'error'}
        refused = client.post('/api/v1/payments/staff/refunds/', body, format='json', HTTP_IDEMPOTENCY_KEY='refund-test-0001')
        self.assertEqual(refused.json()['code'], 'second_factor_required')
        self.open_step_up(self.finance)
        done = client.post('/api/v1/payments/staff/refunds/', body, format='json', HTTP_IDEMPOTENCY_KEY='refund-test-0001')
        self.assertEqual(done.status_code, 201)


class MeStaffBlockTests(BackofficeBase):
    """DEMO-5 : `GET accounts/me/` expose les droits du personnel (calculés côté serveur, sans détail de rôle)."""

    def staff_block(self, user):
        response = self.client_for(user).get('/api/v1/accounts/me/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('groups', response.json())
        return response.json()['staff']

    def test_finance_staff(self):
        User.objects.filter(pk=self.finance.pk).update(is_staff=True)
        block = self.staff_block(self.finance)
        self.assertEqual(block, {'is_staff': True, 'backoffice': {'features': False, 'finance': True, 'finance_export': True}})

    def test_administrator(self):
        User.objects.filter(pk=self.admin.pk).update(is_staff=True)
        block = self.staff_block(self.admin)
        self.assertTrue(block['is_staff'])
        self.assertTrue(block['backoffice']['features'])

    def test_block_follows_has_perm_like_the_views(self):
        # S-DONNÉES-1 : le bloc suit `has_perm` d'un compte actif, comme les vues (qui ne regardent pas `is_staff`) ;
        # `is_staff` reste exposé tel quel. Un compte sans droit n'a rien.
        User.objects.filter(pk=self.finance.pk).update(is_staff=False)
        self.assertEqual(self.staff_block(self.finance),
                         {'is_staff': False, 'backoffice': {'features': False, 'finance': True, 'finance_export': True}})
        User.objects.filter(pk=self.finance.pk).update(is_active=False)
        self.assertEqual(self.staff_block(self.finance)['backoffice'], {'features': False, 'finance': False, 'finance_export': False})
        self.assertEqual(self.staff_block(self.plain)['backoffice'], {'features': False, 'finance': False, 'finance_export': False})

    def test_anonymous_refused(self):
        self.assertEqual(APIClient().get('/api/v1/accounts/me/').status_code, 401)

from datetime import timedelta

from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.identity.models import User

from . import digest, push, services
from .models import DigestLog, Notification, NotificationPreference, PushSubscription

BASE = '/api/v1/interactions/'
SUB = {'endpoint': 'https://push.example.com/abc', 'keys': {'p256dh': 'P', 'auth': 'A'}}


class PushTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='a@example.com', password='x', full_name='A')
        self.other = User.objects.create_user(email='b@example.com', password='x', full_name='B')
        push.FakePushProvider.sent.clear()

    def test_vapid_key_public(self):
        with override_settings(VAPID_PUBLIC_KEY='PUB'):
            data = self.client.get(BASE + 'push/vapid-key/').data
        self.assertEqual(data, {'public_key': 'PUB', 'enabled': True})

    def test_subscribe_list_unsubscribe_without_leaking_keys(self):
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.post(BASE + 'push/devices/', SUB, format='json').status_code, 201)
        self.assertEqual(self.client.post(BASE + 'push/devices/', SUB, format='json').status_code, 200)
        rows = self.client.get(BASE + 'push/devices/').data
        self.assertEqual(len(rows), 1)
        self.assertNotIn('p256dh', rows[0])
        self.assertNotIn('auth', rows[0])
        self.assertEqual(self.client.delete(BASE + 'push/devices/', {'endpoint': SUB['endpoint']}, format='json').status_code, 204)
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_requires_auth_and_https(self):
        self.assertEqual(self.client.post(BASE + 'push/devices/', SUB, format='json').status_code, 401)
        self.client.force_authenticate(self.user)
        bad = {**SUB, 'endpoint': 'http://x.example.com/a'}
        self.assertEqual(self.client.post(BASE + 'push/devices/', bad, format='json').status_code, 400)

    def test_cannot_delete_foreign_subscription(self):
        sub = PushSubscription.objects.create(user=self.other, endpoint='https://p.example.com/z', p256dh='p', auth='a')
        self.client.force_authenticate(self.user)
        self.client.delete(f'{BASE}push/devices/{sub.id}/')
        self.assertTrue(PushSubscription.objects.filter(id=sub.id).exists())

    def test_notification_pushed_with_generic_content(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://p.example.com/1', p256dh='p', auth='a')
        with self.captureOnCommitCallbacks(execute=True):
            services.notify(user_id=self.user.id, notification_type=services.MESSAGE,
                            title='Marie K. : bonjour', content='secret 0812345678', link='/messages')
        self.assertEqual(len(push.FakePushProvider.sent), 1)
        payload = push.FakePushProvider.sent[0]['payload']
        self.assertNotIn('Marie', str(payload))
        self.assertNotIn('0812345678', str(payload))

    def test_push_preference_respected(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://p.example.com/1', p256dh='p', auth='a')
        NotificationPreference.objects.create(user=self.user, notification_type=services.MESSAGE, push_enabled=False)
        with self.captureOnCommitCallbacks(execute=True):
            services.notify(user_id=self.user.id, notification_type=services.MESSAGE, title='t', content='c')
        self.assertEqual(push.FakePushProvider.sent, [])

    def test_preferences_api(self):
        self.client.force_authenticate(self.user)
        data = self.client.patch(BASE + 'notification-preferences/', {
            'preferences': [{'notification_type': 'MESSAGE', 'push_enabled': False}], 'digest_enabled': False,
        }, format='json').data
        msg = next(p for p in data['preferences'] if p['notification_type'] == 'MESSAGE')
        self.assertEqual((msg['push_enabled'], msg['mail_enabled'], data['digest_enabled']), (False, True, False))


class DigestTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='a@example.com', password='x', full_name='Alice')
        self.quiet = User.objects.create_user(email='q@example.com', password='x', full_name='Q')
        services.notify(user_id=self.user.id, notification_type=services.SYSTEM, title='Bienvenue', content='c')

    def test_sends_once_per_day(self):
        call_command('send_daily_digest')
        call_command('send_daily_digest')
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ['a@example.com'])
        self.assertIn('Bienvenue', msg.body)
        self.assertIn('/api/v1/interactions/digest/unsubscribe/?token=', msg.body)
        self.assertEqual(DigestLog.objects.count(), 1)

    def test_skips_read_old_and_muted(self):
        Notification.objects.update(is_read=True)
        call_command('send_daily_digest')
        self.assertEqual(len(mail.outbox), 0)
        Notification.objects.update(is_read=False, created_at=timezone.now() - timedelta(hours=30))
        call_command('send_daily_digest')
        self.assertEqual(len(mail.outbox), 0)
        Notification.objects.update(created_at=timezone.now())
        NotificationPreference.objects.create(user=self.user, notification_type=services.SYSTEM, email_enabled=False)
        call_command('send_daily_digest')
        self.assertEqual(len(mail.outbox), 0)

    def test_unsubscribe_one_click(self):
        token = digest.make_unsubscribe_token(self.user.id)
        resp = self.client.get(f'{BASE}digest/unsubscribe/?token={token}')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        call_command('send_daily_digest')
        self.assertEqual(len(mail.outbox), 0)

    def test_unsubscribe_bad_token(self):
        self.assertEqual(self.client.get(BASE + 'digest/unsubscribe/?token=nope').status_code, 400)
        self.assertEqual(self.client.post(BASE + 'digest/unsubscribe/?token=nope').status_code, 400)

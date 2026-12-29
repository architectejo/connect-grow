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
SUB = {'endpoint': 'https://fcm.googleapis.com/fcm/send/abc', 'keys': {'p256dh': 'P', 'auth': 'A'}}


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
        bad = {**SUB, 'endpoint': 'http://fcm.googleapis.com/a'}
        self.assertEqual(self.client.post(BASE + 'push/devices/', bad, format='json').status_code, 400)

    def test_cannot_delete_foreign_subscription(self):
        sub = PushSubscription.objects.create(user=self.other, endpoint='https://fcm.googleapis.com/fcm/send/pz', p256dh='p', auth='a')
        self.client.force_authenticate(self.user)
        self.client.delete(f'{BASE}push/devices/{sub.id}/')
        self.assertTrue(PushSubscription.objects.filter(id=sub.id).exists())

    def test_notification_pushed_with_generic_content(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/p1', p256dh='p', auth='a')
        with self.captureOnCommitCallbacks(execute=True):
            services.notify(user_id=self.user.id, notification_type=services.MESSAGE,
                            title='Marie K. : bonjour', content='secret 0812345678', link='/messages')
        self.assertEqual(push.FakePushProvider.sent, [])  # rien dans la requête : envoi différé
        call_command('send_push')
        call_command('send_push')  # idempotent
        self.assertEqual(len(push.FakePushProvider.sent), 1)
        payload = push.FakePushProvider.sent[0]['payload']
        self.assertNotIn('Marie', str(payload))
        self.assertNotIn('0812345678', str(payload))

    def test_push_preference_respected(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/p1', p256dh='p', auth='a')
        NotificationPreference.objects.create(user=self.user, notification_type=services.MESSAGE, push_enabled=False)
        with self.captureOnCommitCallbacks(execute=True):
            services.notify(user_id=self.user.id, notification_type=services.MESSAGE, title='t', content='c')
        call_command('send_push')
        self.assertEqual(push.FakePushProvider.sent, [])

    def test_preferences_api(self):
        self.client.force_authenticate(self.user)
        data = self.client.patch(BASE + 'notification-preferences/', {
            'preferences': [{'notification_type': 'MESSAGE', 'push_enabled': False}], 'digest_enabled': False,
        }, format='json').data
        msg = next(p for p in data['preferences'] if p['notification_type'] == 'MESSAGE')
        self.assertEqual((msg['push_enabled'], msg['mail_enabled'], data['digest_enabled']), (False, True, False))


class PushHardeningTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(email='a@example.com', password='x', full_name='A')
        self.other = User.objects.create_user(email='b@example.com', password='x', full_name='B')
        push.FakePushProvider.sent.clear()

    def subscribe(self, endpoint):
        return self.client.post(BASE + 'push/devices/', {**SUB, 'endpoint': endpoint}, format='json')

    def test_endpoint_allowlist_ip_port_and_credentials_refused(self):
        self.client.force_authenticate(self.user)
        for endpoint in ('https://169.254.169.254/latest', 'https://127.0.0.1/x', 'https://[::1]/x',
                         'https://evil.example.com/x', 'https://fcm.googleapis.com:8443/x',
                         'https://user:pw@fcm.googleapis.com/x', 'https://fcm.googleapis.com.evil.com/x',
                         'https://evilpush.apple.com/x', 'http://fcm.googleapis.com/x'):
            self.assertEqual(self.subscribe(endpoint).status_code, 400, endpoint)
        for endpoint in ('https://fcm.googleapis.com/fcm/send/a', 'https://updates.push.services.mozilla.com/wpush/v2/a',
                         'https://web.push.apple.com/a', 'https://wns2.notify.windows.com/a'):
            self.assertEqual(self.subscribe(endpoint).status_code, 201, endpoint)

    def test_private_dns_resolution_is_refused_at_send(self):
        from unittest import mock

        from . import push_security
        private = [(2, 1, 6, '', ('10.0.0.5', 443))]
        with mock.patch('socket.getaddrinfo', return_value=private):
            with self.assertRaises(push_security.EndpointRefused):
                push_security.assert_public_host('https://fcm.googleapis.com/x')
        for address in ('127.0.0.1', '169.254.169.254', '192.168.1.1'):
            with mock.patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', (address, 443))]):
                with self.assertRaises(push_security.EndpointRefused):
                    push_security.assert_public_host('https://fcm.googleapis.com/x')
        with mock.patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('142.250.74.10', 443))]):
            push_security.assert_public_host('https://fcm.googleapis.com/x')  # public : accepté

    def test_pywebpush_provider_does_not_post_to_private_address(self):
        from unittest import mock

        sub = PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/z',
                                              p256dh='p', auth='a')
        with mock.patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.0.0.5', 443))]):
            from . import push_security
            with self.assertRaises(push_security.EndpointRefused):
                push.PywebpushProvider().send(sub, {})

    def test_endpoint_of_another_account_is_not_reassigned(self):
        PushSubscription.objects.create(user=self.other, endpoint=SUB['endpoint'], p256dh='old', auth='old')
        self.client.force_authenticate(self.user)
        response = self.client.post(BASE + 'push/devices/', SUB, format='json')
        self.assertEqual(response.status_code, 409)
        row = PushSubscription.objects.get(endpoint=SUB['endpoint'])
        self.assertEqual((row.user_id, row.p256dh), (self.other.pk, 'old'))

    def test_preferences_patch_with_non_list_is_400(self):
        self.client.force_authenticate(self.user)
        for body in ({'preferences': 'MESSAGE'}, {'preferences': {'notification_type': 'MESSAGE'}}, {'preferences': 5},
                     ['MESSAGE'], {'preferences': ['x']}):
            self.assertEqual(self.client.patch(BASE + 'notification-preferences/', body, format='json').status_code, 400, body)
        self.assertEqual(self.client.patch(BASE + 'notification-preferences/', {'digest_enabled': False},
                                           format='json').status_code, 200)

    def test_preferences_patch_item_errors_are_indexed_by_position(self):
        # DRF 3.18 (SEC-DJ52) : seuls les éléments en erreur, sous leur position (plus de liste).
        self.client.force_authenticate(self.user)
        response = self.client.patch(BASE + 'notification-preferences/', {'preferences': [
            {'notification_type': 'MESSAGE', 'push_enabled': False}, {'push_enabled': False},
        ]}, format='json')
        self.assertEqual(response.status_code, 400)
        errors = response.json()
        self.assertEqual(list(errors), ['1'])
        self.assertEqual(list(errors['1']), ['notification_type'])
        self.assertFalse(NotificationPreference.objects.filter(user=self.user).exists())

    def test_gone_subscription_is_deleted_on_send(self):
        from unittest import mock

        PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/dead', p256dh='p', auth='a')
        alive = PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/live', p256dh='p', auth='a')

        def fake_send(self_, subscription, payload):
            if subscription.endpoint.endswith('dead'):
                raise push.PushDeliveryError('gone', gone=True)

        with mock.patch.object(push.FakePushProvider, 'send', fake_send):
            services.notify(user_id=self.user.id, notification_type=services.SYSTEM, title='t', content='c')
            counts = push.send_pending()
        self.assertEqual(counts['pushed'], 1)
        self.assertEqual(list(PushSubscription.objects.values_list('pk', flat=True)), [alive.pk])

    def test_legacy_non_allowlisted_row_is_dropped_not_contacted(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://internal.example.com/x', p256dh='p', auth='a')
        services.notify(user_id=self.user.id, notification_type=services.SYSTEM, title='t', content='c')
        push.send_pending()
        self.assertEqual(push.FakePushProvider.sent, [])
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_invisible_notification_is_not_pushed(self):
        from unittest import mock

        PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/1', p256dh='p', auth='a')
        services.notify(user_id=self.user.id, notification_type=services.SYSTEM, title='t', content='c')
        with mock.patch.object(services, 'visible_notifications', return_value=Notification.objects.none()):
            push.send_pending()
        self.assertEqual(push.FakePushProvider.sent, [])

    def test_batch_is_bounded_and_old_notifications_dropped(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/1', p256dh='p', auth='a')
        for _ in range(3):
            services.notify(user_id=self.user.id, notification_type=services.SYSTEM, title='t', content='c')
        self.assertEqual(push.send_pending(limit=2)['notified'], 2)
        self.assertEqual(Notification.objects.filter(push_pending=True).count(), 1)
        Notification.objects.update(created_at=timezone.now() - timedelta(hours=5))
        counts = push.send_pending()
        self.assertEqual((counts['notified'], counts['dropped']), (0, 1))

    def test_creating_a_notification_does_not_send_in_the_request(self):
        PushSubscription.objects.create(user=self.user, endpoint='https://fcm.googleapis.com/fcm/send/1', p256dh='p', auth='a')
        with self.captureOnCommitCallbacks(execute=True):
            services.notify(user_id=self.user.id, notification_type=services.SYSTEM, title='t', content='c')
        self.assertEqual(push.FakePushProvider.sent, [])
        self.assertTrue(Notification.objects.get().push_pending)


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

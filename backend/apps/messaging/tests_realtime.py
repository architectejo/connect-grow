"""Temps réel de la messagerie et des notifications (L2-09) : authentification par première trame, destinataires,
refus d'un tiers, retrait d'un membre, expiration, lecture et compteurs de non lus."""
import asyncio
from datetime import timedelta

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from apps.identity.models import Membership, Organization, User
from apps.notifications import services as notification_services
from backend.asgi import application

from . import services
from .consumers import MessagingConsumer
from .models import Conversation

CONVERSATIONS = '/api/v1/interactions/conversations/'
ORIGIN = [(b'origin', b'http://localhost:8080')]
LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}


def make_world():
    def user(email, name):
        return User.objects.create_user(email=f'{email}@example.com', password='x', full_name=name)

    org = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
    world = {
        'org': org, 'owner': user('owner', 'Membre Owner'), 'admin': user('admin', 'Membre Admin'),
        'editor': user('editor', 'Membre Editor'), 'buyer': user('buyer', 'Marie Kabongo'),
        'stranger': user('stranger', 'Un Tiers'),
    }
    for key, role in (('owner', 'OWNER'), ('admin', 'ADMIN'), ('editor', 'EDITOR')):
        Membership.objects.create(organization=org, user=world[key], role=role)
    conversation = Conversation.objects.create(seller_context_type='ORGANIZATION', seller_context_id=org.pk)
    conversation.participants.add(world['buyer'])
    world['conversation'] = conversation
    return world


@override_settings(CHANNEL_LAYERS=LAYERS)
class RealtimeTests(TransactionTestCase):
    def setUp(self):
        self.w = make_world()
        self.sockets = []

    async def open(self, path='/ws/messaging/', headers=ORIGIN):
        socket = WebsocketCommunicator(application, path, headers=headers)
        connected, _ = await socket.connect()
        if connected:
            self.sockets.append(socket)
        return socket, connected

    async def login(self, user, path='/ws/messaging/', token=None):
        socket, connected = await self.open(path)
        self.assertTrue(connected)
        token = token or str(await database_sync_to_async(AccessToken.for_user)(user))
        await socket.send_json_to({'type': 'auth', 'token': token})
        self.assertEqual(await socket.receive_json_from(), {'type': 'ready'})
        return socket

    async def assert_closed(self, socket, code):
        self.assertEqual(await socket.receive_output(timeout=3), {'type': 'websocket.close', 'code': code})

    async def close_all(self):
        for socket in self.sockets:
            try:
                await socket.disconnect()
            except asyncio.CancelledError:
                pass

    def send(self, sender, content='Bonjour'):
        return database_sync_to_async(services.send_message)(
            conversation=self.w['conversation'], sender=self.w[sender], content=content,
        )

    async def test_invalid_expired_refresh_or_missing_token_is_closed_with_4401(self):
        expired = AccessToken.for_user(self.w['buyer'])
        expired.set_exp(lifetime=-timedelta(minutes=1))
        refresh = await database_sync_to_async(RefreshToken.for_user)(self.w['buyer'])
        for frame in (
            {'type': 'auth', 'token': 'faux'}, {'type': 'auth', 'token': str(expired)},
            {'type': 'auth', 'token': str(refresh)}, {'type': 'auth'}, {'type': 'ping'},
        ):
            socket, _ = await self.open()
            await socket.send_json_to(frame)
            await self.assert_closed(socket, 4401)
        await self.close_all()

    async def test_deactivated_account_malformed_frame_silence_and_foreign_origin_are_refused(self):
        token = str(AccessToken.for_user(self.w['stranger']))
        await database_sync_to_async(User.objects.filter(pk=self.w['stranger'].pk).update)(is_active=False)
        socket, _ = await self.open('/ws/notifications/')
        await socket.send_json_to({'type': 'auth', 'token': token})
        await self.assert_closed(socket, 4401)

        socket, _ = await self.open()
        await socket.send_to(text_data='pas du json')
        await self.assert_closed(socket, 4400)

        original, MessagingConsumer.auth_timeout = MessagingConsumer.auth_timeout, 0.05
        try:
            socket, _ = await self.open()
            await self.assert_closed(socket, 4408)
        finally:
            MessagingConsumer.auth_timeout = original

        _, connected = await self.open(headers=[(b'origin', b'https://malveillant.example')])
        self.assertFalse(connected)
        await self.close_all()

    async def test_message_reaches_buyer_and_authorized_team_only(self):
        buyer = await self.login(self.w['buyer'])
        owner = await self.login(self.w['owner'])
        admin = await self.login(self.w['admin'])
        editor = await self.login(self.w['editor'])
        stranger = await self.login(self.w['stranger'])
        message = await self.send('buyer')
        expected = {
            'type': 'message.created', 'conversation': str(self.w['conversation'].pk), 'message': str(message.pk),
        }
        for socket in (buyer, owner, admin):
            self.assertEqual(await socket.receive_json_from(), expected)  # identifiants seulement
        self.assertTrue(await editor.receive_nothing())  # rôle sans `message.reply`
        self.assertTrue(await stranger.receive_nothing())

        reply = await self.send('owner', 'Réponse')  # au nom de l'organisation
        self.assertEqual((await buyer.receive_json_from())['message'], str(reply.pk))
        await self.close_all()

    async def test_revoked_member_receives_nothing_more(self):
        admin = await self.login(self.w['admin'])
        owner = await self.login(self.w['owner'])
        await database_sync_to_async(
            Membership.objects.filter(user=self.w['admin']).update
        )(status=Membership.STATUS_REVOKED)
        await self.send('buyer')
        self.assertEqual((await owner.receive_json_from())['type'], 'message.created')
        self.assertTrue(await admin.receive_nothing())
        await self.close_all()

    async def test_delivery_rechecks_access_even_if_an_event_is_addressed_to_a_third_party(self):
        from apps.common.realtime import publish

        stranger = await self.login(self.w['stranger'])
        await database_sync_to_async(publish)(
            'messaging', [self.w['stranger'].pk],
            {'type': 'message.created', 'conversation': str(self.w['conversation'].pk)},
        )
        self.assertTrue(await stranger.receive_nothing())
        await self.close_all()

    async def test_connection_closes_when_the_token_expires_and_answers_ping(self):
        token = AccessToken.for_user(self.w['buyer'])
        token.set_exp(lifetime=timedelta(seconds=2))
        socket = await self.login(self.w['buyer'], token=str(token))
        await socket.send_json_to({'type': 'ping'})
        self.assertEqual(await socket.receive_json_from(), {'type': 'pong'})
        await self.assert_closed(socket, 4401)
        await self.close_all()

    async def test_notifications_are_pushed_to_their_owner_only(self):
        buyer = await self.login(self.w['buyer'], '/ws/notifications/')
        stranger = await self.login(self.w['stranger'], '/ws/notifications/')
        notification = await database_sync_to_async(notification_services.notify)(
            user_id=self.w['buyer'].pk, notification_type=notification_services.SYSTEM, title='T', content='C',
        )
        self.assertEqual(
            await buyer.receive_json_from(), {'type': 'notification.created', 'notification': str(notification.pk)},
        )
        self.assertTrue(await stranger.receive_nothing())
        await database_sync_to_async(notification_services.mark_all_read)(self.w['buyer'].pk)
        self.assertEqual(await buyer.receive_json_from(), {'type': 'notifications.changed'})
        await self.close_all()

    async def test_organization_notification_is_not_pushed_to_a_non_member(self):
        stranger = await self.login(self.w['stranger'], '/ws/notifications/')
        await database_sync_to_async(notification_services.notify)(
            user_id=self.w['stranger'].pk, notification_type=notification_services.MESSAGE, title='T', content='C',
            context=('ORGANIZATION', self.w['org'].pk),
        )
        self.assertTrue(await stranger.receive_nothing())
        await self.close_all()


class UnreadTests(TestCase):
    def setUp(self):
        self.w = make_world()
        self.url = f"{CONVERSATIONS}{self.w['conversation'].pk}/read/"
        for _ in range(2):
            services.send_message(conversation=self.w['conversation'], sender=self.w['buyer'], content='Bonjour')

    def client_for(self, key, org=False):
        client = APIClient()
        client.force_authenticate(self.w[key])
        if org:
            client.defaults['HTTP_X_CONTEXT'] = f"ORGANIZATION:{self.w['org'].pk}"
        return client

    def unread(self, key, org=False):
        return self.client_for(key, org).get(CONVERSATIONS).json()[0]['unread_count']

    def test_team_inbox_shares_the_read_state_and_the_buyer_counts_replies(self):
        self.assertEqual(self.unread('owner', org=True), 2)
        self.assertEqual(self.unread('buyer'), 0)  # ses propres messages ne comptent pas
        self.assertEqual(self.client_for('admin').post(self.url).json(), {'marked': 2})
        self.assertEqual(self.unread('owner', org=True), 0)
        services.send_message(conversation=self.w['conversation'], sender=self.w['owner'], content='Réponse')
        self.assertEqual(self.unread('buyer'), 1)
        self.assertEqual(self.unread('admin', org=True), 0)  # message d'un collègue
        self.assertEqual(self.client_for('buyer').post(self.url).json(), {'marked': 1})
        self.assertEqual(self.unread('buyer'), 0)

    def test_third_party_and_unauthorized_role_cannot_mark_as_read(self):
        for key in ('stranger', 'editor'):
            self.assertEqual(self.client_for(key).post(self.url).status_code, 404)
        self.assertEqual(APIClient().post(self.url).status_code, 401)
        self.assertEqual(self.unread('owner', org=True), 2)

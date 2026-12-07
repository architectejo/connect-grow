"""Socle temps réel partagé par `messaging` et `notifications` (CDC §3.15 et §5.5).

Règles communes :
- WebSocket en SENS UNIQUE (serveur vers client) : toute action passe par l'API HTTP, qui reste le seul juge ;
- les événements ne portent que des identifiants : le client relit les données par HTTP (aucune donnée personnelle
  diffusée, la diffusion ne crée rien) ;
- authentification par la PREMIÈRE TRAME `{"type": "auth", "token": "<jeton d'accès>"}` : le jeton n'apparaît ni dans
  l'URL ni dans un en-tête, donc dans aucun journal d'accès ;
- un groupe par compte ; les destinataires sont calculés à chaque émission et revérifiés à la livraison ;
- indépendant du type de channel layer.
"""
import asyncio
import json
import logging
import time

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.layers import get_channel_layer
from django.contrib.auth import get_user_model
from rest_framework.exceptions import APIException
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import TokenError

logger = logging.getLogger(__name__)

CLOSE_BAD_FRAME = 4400
CLOSE_UNAUTHORIZED = 4401  # jeton absent, invalide, expiré, ou compte désactivé
CLOSE_AUTH_TIMEOUT = 4408
MAX_FRAME_LENGTH = 4096
EVENT_TYPE = 'realtime.event'


def user_group(prefix, user_id) -> str:
    return f'{prefix}.user.{str(user_id).replace("-", "")}'


def publish(prefix, user_ids, payload) -> None:
    """Diffuse `payload` aux comptes donnés. À appeler après validation de la transaction. Un échec n'est jamais
    remonté à l'appelant : la donnée est enregistrée, le client la relira par HTTP."""
    try:
        layer = get_channel_layer()
        if layer is None:
            return
        send = async_to_sync(layer.group_send)
        for user_id in set(user_ids):
            send(user_group(prefix, user_id), {'type': EVENT_TYPE, 'payload': payload})
    except Exception:  # noqa: BLE001  (le temps réel ne doit jamais faire échouer une écriture)
        logger.warning("Diffusion temps réel impossible (%s).", prefix, exc_info=True)


@database_sync_to_async
def _authenticate(raw_token):
    """Mêmes règles que l'API HTTP (signature, expiration, compte actif). Renvoie `(user, exp)` ou None."""
    authentication = JWTAuthentication()
    try:
        token = authentication.get_validated_token(raw_token.encode())
        return authentication.get_user(token), int(token['exp'])
    except (APIException, TokenError, KeyError, ValueError, TypeError):
        return None


@database_sync_to_async
def _is_active(user_id):
    return get_user_model().objects.filter(pk=user_id, is_active=True).exists()


class AuthenticatedPushConsumer(AsyncWebsocketConsumer):
    """Consumer de base. Les sous-classes définissent `group_prefix` et `is_allowed(payload)`."""

    group_prefix = ''
    auth_timeout = 10

    async def connect(self):
        self.user = None
        self.group = None
        self.expires_at = 0
        self._timer = None
        await self.accept()
        self._schedule(self.auth_timeout, CLOSE_AUTH_TIMEOUT)

    def _schedule(self, delay, code):
        if self._timer is not None:
            self._timer.cancel()

        async def close_later():
            await asyncio.sleep(max(delay, 0))
            self._timer = None
            await self._shut(code)

        self._timer = asyncio.ensure_future(close_later())

    async def _shut(self, code):
        await self._leave()
        self.user = None
        await self.close(code=code)

    async def _leave(self):
        if self.group is not None:
            await self.channel_layer.group_discard(self.group, self.channel_name)
            self.group = None

    async def disconnect(self, code):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        await self._leave()

    async def receive(self, text_data=None, bytes_data=None):
        try:
            if text_data is None or len(text_data) > MAX_FRAME_LENGTH:
                raise ValueError
            frame = json.loads(text_data)
            kind = frame['type']
        except (ValueError, KeyError, TypeError):
            await self._shut(CLOSE_BAD_FRAME)
            return
        if self.user is None:
            await self._login(kind, frame.get('token'))
        elif kind == 'ping':
            await self._send({'type': 'pong'})
        else:
            await self._send({'type': 'error', 'code': 'unsupported'})

    async def _login(self, kind, token):
        result = await _authenticate(token) if kind == 'auth' and isinstance(token, str) else None
        if result is None:
            await self._shut(CLOSE_UNAUTHORIZED)
            return
        self.user, self.expires_at = result
        self.group = user_group(self.group_prefix, self.user.pk)
        await self.channel_layer.group_add(self.group, self.channel_name)
        self._schedule(self.expires_at - time.time(), CLOSE_UNAUTHORIZED)  # fermeture à l'expiration du jeton
        await self._send({'type': 'ready'})

    async def _send(self, data):
        await self.send(text_data=json.dumps(data))

    async def realtime_event(self, event):
        if self.user is None:
            return
        if time.time() >= self.expires_at or not await _is_active(self.user.pk):
            await self._shut(CLOSE_UNAUTHORIZED)
            return
        if await self.is_allowed(event['payload']):
            await self._send(event['payload'])

    async def is_allowed(self, payload) -> bool:
        raise NotImplementedError

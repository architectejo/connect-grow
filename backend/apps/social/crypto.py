"""Chiffrement du jeton de page (Fernet).

Clé dédiée `settings.SOCIAL_TOKEN_KEY` (séparée de `SECRET_KEY`, qui signe aussi les JWT) : tout texte secret, dérivé par
SHA-256. REPLI documenté : si elle est vide, la clé reste dérivée de `SECRET_KEY` (schéma historique). Le déchiffrement
essaie la clé dédiée puis, à défaut, le repli : les jetons existants restent lisibles quand on introduit la clé dédiée
(ils sont rechiffrés à la prochaine connexion de la page). Changer la clé en service invalide les jetons : reconnecter les pages.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet_from(secret: str) -> Fernet:
    digest = hashlib.sha256(('social-token:' + secret).encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _keys():
    dedicated = getattr(settings, 'SOCIAL_TOKEN_KEY', '') or ''
    keys = [_fernet_from(dedicated)] if dedicated else []
    keys.append(_fernet_from(settings.SECRET_KEY))  # repli historique
    return keys


def encrypt(value: str) -> str:
    return _keys()[0].encrypt(value.encode('utf-8')).decode('ascii')


def decrypt(value: str) -> str:
    for fernet in _keys():
        try:
            return fernet.decrypt(value.encode('ascii')).decode('utf-8')
        except (InvalidToken, ValueError):
            continue
    return ''

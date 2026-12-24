"""Fichiers chiffrés des soumissions (ADR 0013) : écriture durable et suppression différée sans risque.

Règles communes au dépôt (`services.submit`) et aux commandes de masse (`key_migration`) :
- le nom utilisé est celui RENVOYÉ par `storage.save` (le stockage peut le changer en cas de collision) ;
- le nouveau fichier est forcé sur disque (`fsync` quand le stockage a un chemin local) et relu avant que la ligne ne le
  référence : une coupure de courant après la validation de la ligne ne doit pas laisser un fichier vide ou tronqué ;
- l'ancien fichier n'est effacé qu'après validation de la transaction, en mode « robuste » : un échec de suppression est
  journalisé sans remonter, pour qu'aucun code d'erreur n'efface le NOUVEAU fichier déjà référencé. Le fichier non
  effacé devient un orphelin listé par `rotate_tender_keys --report`.
"""
import os

from django.core.files.base import ContentFile
from django.db import transaction


class FileWriteCheckError(OSError):
    """Le fichier relu ne correspond pas à ce qui a été écrit (message sans contenu)."""


def _fsync(storage, name):
    try:
        path = storage.path(name)
    except NotImplementedError:  # stockage distant : la relecture ci-dessous reste la garantie
        return
    fd = os.open(path, os.O_RDWR | getattr(os, 'O_BINARY', 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    if os.name == 'posix':  # entrée de répertoire durable (impossible à ouvrir ainsi sous Windows)
        directory = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def save_durably(storage, name, data: bytes, max_length=None) -> str:
    """Écrit `data` (chiffré, sauf retour arrière de développement) et renvoie le nom réellement attribué par le
    stockage, après `fsync` et relecture. En cas d'échec, le fichier écrit est supprimé avant de relever l'erreur."""
    saved = storage.save(name, ContentFile(data), max_length=max_length)
    try:
        _fsync(storage, saved)
        with storage.open(saved, 'rb') as handle:
            if handle.read() != data:
                raise FileWriteCheckError("Le fichier relu diffère du fichier écrit.")
    except Exception:
        storage.delete(saved)
        raise
    return saved


def delete_after_commit(storage, name):
    """Efface `name` après validation de la transaction courante (immédiatement hors transaction). `robust=True` :
    une exception de suppression est journalisée par Django et ne remonte jamais à l'appelant."""
    if not name:
        return

    def delete_replaced_file():  # fonction nommée : Django journalise `__qualname__` en cas d'échec
        storage.delete(name)

    transaction.on_commit(delete_replaced_file, robust=True)

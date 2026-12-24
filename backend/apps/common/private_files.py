"""Documents PDF privés (CV, soumissions d'appels d'offres) : stockage hors `MEDIA_ROOT`, contrôle du contenu et
téléchargement. Aucun modèle ici ; l'autorisation de lecture appartient au domaine appelant (règle 10).
"""
import hashlib
import io
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.http import FileResponse
from rest_framework import serializers


class PrivateDocumentStorage(FileSystemStorage):
    """Sous-classe pour que les migrations ne figent aucun chemin ; aucune URL publique."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('location', str(settings.PRIVATE_DOCUMENTS_ROOT))
        super().__init__(*args, **kwargs)

    def url(self, name):
        raise ValueError("Un document privé n'a pas d'URL : il se télécharge par une vue autorisée.")


def cv_upload_to(instance, filename):
    """Nom généré côté serveur : jamais le nom fourni par l'utilisateur."""
    return f'cv/{uuid.uuid4().hex}.pdf'


def bid_upload_to(instance, filename):
    """Le fichier d'une soumission est toujours chiffré (ADR 0013) : extension `.enc`."""
    return f'bids/{uuid.uuid4().hex}.enc'


def validate_pdf(file, max_mb):
    """PDF réel (signature, pas le nom ni le Content-Type annoncé), taille plafonnée, sans contenu actif.
    Renvoie l'empreinte SHA-256 du contenu. Lève `ValidationError` (DRF)."""
    from apps.identity.kyc_files import pdf_has_active_content  # fonction pure, sans modèle

    if file.size > max_mb * 1024 * 1024:
        raise serializers.ValidationError(f"Le fichier dépasse la taille maximale de {max_mb} Mo.")
    file.seek(0)
    raw = file.read()
    file.seek(0)
    if not raw.startswith(b'%PDF-'):
        raise serializers.ValidationError("Format non accepté. Envoyez un fichier PDF.")
    if pdf_has_active_content(raw):
        raise serializers.ValidationError("Ce PDF contient du contenu actif et n'est pas accepté.")
    return hashlib.sha256(raw).hexdigest()


def private_pdf_response(field_file, download_name):
    """Réponse de téléchargement (pièce jointe, jamais mise en cache) ; `FileNotFoundError` si le fichier manque."""
    handle = field_file.storage.open(field_file.name, 'rb')
    response = FileResponse(handle, as_attachment=True, filename=download_name, content_type='application/pdf')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def private_pdf_bytes_response(content: bytes, download_name):
    """Même réponse que `private_pdf_response`, depuis des octets en mémoire (document déchiffré, jamais écrit).
    `X-Accel-Buffering: no` : Nginx relaie la réponse sans la tamponner dans `proxy_temp_path` (pas de copie du PDF
    déchiffré sur le disque du proxy ; voir backend/README.md)."""
    response = FileResponse(io.BytesIO(content), as_attachment=True, filename=download_name, content_type='application/pdf')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    response['X-Accel-Buffering'] = 'no'
    return response


def delete_file_after_commit(field_file):
    """Efface le fichier une fois la transaction validée (jamais avant)."""
    from django.db import transaction

    if field_file and field_file.name:
        storage, name = field_file.storage, field_file.name
        transaction.on_commit(lambda: storage.delete(name))

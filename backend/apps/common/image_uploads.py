"""Photo envoyée par l'API et portée par une fiche : contrôle à l'entrée, effacement de l'ancien fichier.

Complète `images.py` (limites et ré-encodage au `save()`), dont les fonctions sont réutilisées telles quelles.
"""
import logging

from django.db import transaction

from .images import reencode_image, validate_image_pixels, validate_image_upload_size

logger = logging.getLogger(__name__)


def validate_uploaded_image(file):
    """Validateur d'un `serializers.ImageField` : taille, format et pixels, puis décodage complet. Une image tronquée a un
    en-tête valide ; sans ce décodage, le `save()` du modèle la refuserait en erreur 500."""
    validate_image_upload_size(file)
    validate_image_pixels(file)
    try:
        reencode_image(file)
    finally:
        file.seek(0)


def delete_image_after_commit(stored_file, label):
    """Efface un fichier que plus aucune ligne ne désigne, une fois la transaction validée : un retour arrière garde la
    photo. Un échec du stockage est journalisé, jamais remonté. Chaque `save()` stocke la photo sous un nom unique : un
    fichier n'appartient donc qu'à une ligne. `stored_file` se lit AVANT d'affecter la nouvelle photo."""
    if not stored_file or not stored_file.name:
        return
    storage, name = stored_file.storage, stored_file.name

    def remove():
        try:
            storage.delete(name)
        except Exception:  # selon le stockage, l'échec n'est pas toujours une OSError
            logger.exception("Photo de %s non effacée : %s", label, name)

    transaction.on_commit(remove)

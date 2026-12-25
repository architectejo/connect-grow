"""Photo envoyée par l'API et portée par une fiche : contrôle à l'entrée, effacement de l'ancien fichier.

Complète `images.py` (limites et ré-encodage au `save()`), dont les fonctions sont réutilisées telles quelles.
"""
import logging

from django.core.exceptions import ValidationError
from django.db import transaction

from .images import reencode_image, validate_image_pixels, validate_image_upload_size

logger = logging.getLogger(__name__)


def validate_uploaded_image(file):
    """Validateur d'un `serializers.ImageField` : taille, format et pixels, puis décodage complet. Une image tronquée a un
    en-tête valide ; sans ce décodage, le `save()` du modèle la refuserait en erreur 500."""
    validate_image_upload_size(file)
    try:
        validate_image_pixels(file)
        reencode_image(file)
    except ValidationError:
        raise
    except Exception as exc:  # Pillow lève aussi `SyntaxError` (EXIF abîmé), `struct.error`...
        # Le fichier est presque toujours en cause ; une panne du serveur (mémoire, bibliothèque) se lit dans ce journal.
        # Ni nom de fichier, ni message de l'exception : ils peuvent citer une donnée personnelle.
        logger.warning("Image refusée, décodage impossible : %s", type(exc).__name__)
        raise ValidationError("Fichier image invalide.", code='invalid_image') from exc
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


class UploadedImageAdminMixin:
    """Admin d'une fiche à photo (`uploaded_image` : nom du champ) : mêmes refus que l'API, et l'ancien fichier part quand
    la photo est remplacée ou effacée. Se place avant `ModelAdmin` dans la liste des classes de base."""

    uploaded_image = 'image'

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if field is not None and db_field.name == self.uploaded_image:
            field.validators = [*field.validators, validate_uploaded_image]
        return field

    def save_model(self, request, obj, form, change):
        if change and self.uploaded_image in form.changed_data:
            delete_image_after_commit(form.initial.get(self.uploaded_image), f"{obj._meta.label} {obj.pk}")
        super().save_model(request, obj, form, change)

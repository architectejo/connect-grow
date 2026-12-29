"""Tests des photos envoyées : fichiers que l'API doit refuser en 400 et suivi des fichiers stockés."""
import io
import random
from unittest import mock

from django.conf import settings
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.common.testing_clock import OrderedClockMixin
from apps.moderation.models import AuditLog

from .factories import make_test_image

INVALID_IMAGE = "Fichier image invalide."
DAMAGED_EXIF = b'Exif\x00\x00bloc abime'  # en-tête TIFF illisible : Pillow lève une `SyntaxError` en PNG et en WebP


def _truncated_jpeg():
    """En-tête lisible mais pixels manquants : seul un décodage complet la refuse."""
    buffer = io.BytesIO()
    Image.frombytes('RGB', (120, 120), random.Random(1).randbytes(120 * 120 * 3)).save(buffer, format='JPEG')
    raw = buffer.getvalue()
    return SimpleUploadedFile('photo.jpg', raw[:len(raw) // 2], content_type='image/jpeg')


def _too_heavy():
    raw = make_test_image().read()
    return SimpleUploadedFile('photo.jpg', raw + b'\0' * settings.PROFILE_IMAGE_MAX_BYTES, content_type='image/jpeg')


def _too_many_pixels():
    buffer = io.BytesIO()
    Image.new('1', (4000, settings.PROFILE_IMAGE_MAX_PIXELS // 4000 + 1)).save(buffer, format='PNG')
    return SimpleUploadedFile('photo.png', buffer.getvalue(), content_type='image/png')


# {cas: (fabrique du fichier, message attendu)}. Le message d'un fichier qui n'est pas une image vient de DRF.
REFUSED_IMAGES = {
    'trop lourde': (
        _too_heavy, f"L'image dépasse la taille maximale de {settings.PROFILE_IMAGE_MAX_BYTES // (1024 * 1024)} Mo."),
    'trop de pixels': (_too_many_pixels, "Les dimensions de l'image sont trop grandes."),
    'format refusé': (lambda: make_test_image('photo.bmp', fmt='BMP'), INVALID_IMAGE),
    'pas une image': (
        lambda: SimpleUploadedFile('photo.jpg', b'%PDF-1.4 faux', content_type='image/jpeg'), "Transférez une image valide"),
    'tronquée': (_truncated_jpeg, INVALID_IMAGE),
    'EXIF abîmé, PNG': (lambda: make_test_image('photo.png', fmt='PNG', exif=DAMAGED_EXIF), INVALID_IMAGE),
    'EXIF abîmé, WebP': (lambda: make_test_image('photo.webp', fmt='WEBP', exif=DAMAGED_EXIF), INVALID_IMAGE),
}


def stored_files(folder):
    """Noms des fichiers présents dans un dossier du stockage public."""
    return set(default_storage.listdir(folder)[1]) if default_storage.exists(folder) else set()


class RefusedImagesMixin:
    """Aucun des fichiers de `REFUSED_IMAGES` n'est accepté ni écrit dans le stockage, par l'API comme par l'admin."""

    photo_field = 'image'

    def assert_refused(self, send, folder):
        """`send(fichier)` appelle l'API : 400 sur le champ de la photo, et sur lui seul."""
        before = stored_files(folder)
        for case, (build, message) in REFUSED_IMAGES.items():
            with self.subTest(cas=case):
                response = send(build())
                self.assertEqual(response.status_code, 400, response.content[:200])
                self.assertEqual(list(response.json()), [self.photo_field])
                self.assertIn(message, response.json()[self.photo_field][0])
        self.assertEqual(stored_files(folder), before)

    def assert_refused_in_admin(self, send, folder):
        """`send(fichier)` poste la page de l'admin : elle se réaffiche avec une erreur sur la photo."""
        before = stored_files(folder)
        for case, (build, _) in REFUSED_IMAGES.items():
            with self.subTest(cas=case):
                response = send(build())
                self.assertEqual(response.status_code, 200, response.content[:200])
                self.assertEqual(list(response.context['adminform'].form.errors), [self.photo_field])
        self.assertEqual(stored_files(folder), before)


class EditablePhotoContract(OrderedClockMixin, RefusedImagesMixin):
    """Contrat d'une fiche dont l'API modifie la photo (`events`, `campaigns`). La classe concrète fournit :
    `photo_folder`, `audit_action`, `services_path`, `api` (client du propriétaire), `create_with(image)` (réponse de la
    création), `new_record()` (fiche publiée sans photo) et `record_url(fiche)`."""

    def setUp(self):
        super().setUp()
        self.api = self.photo_client()
        self.api.raise_request_exception = False  # une erreur serveur se lit comme un 500, pas comme une exception

    def patch_photo(self, record, image):
        if image is None:
            return self.api.patch(self.record_url(record), {'image': None}, format='json')
        return self.api.patch(self.record_url(record), {'image': image}, format='multipart')

    def with_photo(self):
        record = self.new_record()
        response = self.patch_photo(record, make_test_image())
        self.assertEqual(response.status_code, 200, response.content)
        record.refresh_from_db()
        return record, record.image.name

    def assert_kept(self, record, name):
        record.refresh_from_db()
        self.assertEqual(record.image.name, name)
        self.assertTrue(default_storage.exists(name))

    def assert_only_removal_is_accepted(self, record, name, code):
        before = stored_files(self.photo_folder)
        refused = self.patch_photo(record, make_test_image())
        self.assertEqual((refused.status_code, refused.json()['code']), (409, code))
        self.assertEqual(stored_files(self.photo_folder), before)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.patch_photo(record, None).status_code, 200)
        self.assertFalse(default_storage.exists(name))

    def test_refused_at_creation(self):
        self.assert_refused(self.create_with, self.photo_folder)
        self.assertEqual(self.photo_model.objects.count(), 0)

    def test_refused_at_update_keeps_the_current_photo(self):
        record, name = self.with_photo()
        with self.captureOnCommitCallbacks(execute=True):
            self.assert_refused(lambda image: self.patch_photo(record, image), self.photo_folder)
        self.assert_kept(record, name)

    def test_stored_photo_has_no_metadata(self):
        exif = Image.Exif()
        exif[0x010E] = 'secret'
        exif.get_ifd(0x8825)[1] = 'S'  # bloc GPS
        record = self.new_record()
        # Pillow tolère un EXIF abîmé dans un JPEG : la photo est acceptée, et ce bloc retiré comme les autres.
        for block in (exif.tobytes(), DAMAGED_EXIF):
            with self.subTest(exif=block[:12]):
                self.assertEqual(self.patch_photo(record, make_test_image(exif=block)).status_code, 200)
                record.refresh_from_db()
                with default_storage.open(record.image.name) as stored, Image.open(stored) as image:
                    self.assertEqual((image.format, 'exif' in image.info), ('WEBP', False))

    def test_replaced_file_is_deleted_after_the_commit_only(self):
        record, name = self.with_photo()
        with self.captureOnCommitCallbacks() as callbacks:
            self.assertEqual(self.patch_photo(record, make_test_image(color=(0, 0, 255))).status_code, 200)
        self.assertTrue(default_storage.exists(name))
        for callback in callbacks:
            callback()
        self.assertFalse(default_storage.exists(name))
        record.refresh_from_db()
        self.assertTrue(default_storage.exists(record.image.name))

    def test_removed_file_is_deleted_and_the_removal_is_audited(self):
        record, name = self.with_photo()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.patch_photo(record, None)
        self.assertEqual((response.status_code, response.json()['image']), (200, None))
        self.assertFalse(default_storage.exists(name))
        entry = AuditLog.objects.filter(action=self.audit_action, target_id=record.pk).latest('created_at')
        self.assertEqual((entry.actor, entry.details), (self.photo_owner, 'fields=image'))

    def test_an_update_without_photo_keeps_the_file(self):
        record, name = self.with_photo()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.api.patch(
                self.record_url(record), {'description': 'Une description corrigée, assez longue.'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assert_kept(record, name)

    def test_a_failed_update_keeps_the_old_photo(self):
        record, name = self.with_photo()
        with mock.patch(f'{self.services_path}._audit', side_effect=RuntimeError('panne')):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.patch_photo(record, make_test_image()).status_code, 500)
        self.assert_kept(record, name)

    def test_a_failed_deletion_is_logged_and_does_not_break_the_request(self):
        record, _ = self.with_photo()
        with mock.patch.object(FileSystemStorage, 'delete', side_effect=OSError('disque')):
            with self.assertLogs('apps.common.image_uploads', 'ERROR') as logs:
                with self.captureOnCommitCallbacks(execute=True):
                    self.assertEqual(self.patch_photo(record, None).status_code, 200)
        self.assertIn(str(record.pk), logs.output[0])

    def test_the_same_source_photo_is_never_shared(self):
        (first, name), (_, other) = self.with_photo(), self.with_photo()
        self.assertNotEqual(name, other)
        with self.captureOnCommitCallbacks(execute=True):
            self.patch_photo(first, None)
        self.assertFalse(default_storage.exists(name))
        self.assertTrue(default_storage.exists(other))

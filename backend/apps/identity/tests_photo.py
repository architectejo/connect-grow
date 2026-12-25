"""BUG-PHOTO-b : photo de profil refusée en 400 ; fichier effacé au remplacement, au retrait et à la suppression du compte
(règle 10)."""
from unittest import mock

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common.factories import make_test_image
from apps.common.testing_images import DAMAGED_EXIF, RefusedImagesMixin
from apps.jobs.models import JobApplication, JobOffer
from apps.moderation.models import Sanction

from . import legal, services
from .models import KycDocument, Membership, Organization, User

FOLDER = 'profile_photos'


class PhotoBase(RefusedImagesMixin, TestCase):
    photo_field = 'photo'

    def setUp(self):
        cache.clear()
        self.user = self.account('marie@example.com')
        self.client.force_login(User.objects.create_superuser(email='root@example.com', password='x', full_name='Root'))
        self.client.raise_request_exception = False  # une erreur serveur se lit comme un 500, pas comme une exception

    def account(self, email):
        return User.objects.create_user(email=email, password='ancien-mdp-Solide1', full_name='Marie', photo=make_test_image())

    def api(self, user=None):
        client = APIClient(raise_request_exception=False)
        client.force_authenticate(user or User.objects.get(pk=self.user.pk))
        return client

    def patch_photo(self, image, user=None):
        if image is None:
            return self.api(user).patch(reverse('user_me'), {'photo': None}, format='json')
        return self.api(user).patch(reverse('user_me'), {'photo': image}, format='multipart')

    def admin_change(self, **change):
        return self.client.post(reverse('admin:identity_user_change', args=[self.user.pk]), {
            'full_name': 'Marie', 'email': 'marie@example.com', 'is_active': 'on', **change})

    def current(self):
        return User.objects.get(pk=self.user.pk).photo.name

    def assert_kept(self, name):
        self.assertEqual(self.current(), name)
        self.assertTrue(default_storage.exists(name))


class ProfilePhotoTests(PhotoBase):
    def test_refused_by_the_api_keeps_the_current_photo(self):
        name = self.current()
        with self.captureOnCommitCallbacks(execute=True):
            self.assert_refused(self.patch_photo, FOLDER)
        self.assert_kept(name)

    def test_refused_at_registration(self):
        versions = legal.current_versions()
        accounts = User.objects.count()

        def register(image):
            return APIClient(raise_request_exception=False).post(reverse('register'), {
                'email': 'nouveau@example.com', 'password': 'Motdepasse-solide-42', 'full_name': 'Nouveau',
                'accepted_terms_version': versions['cgu'], 'accepted_privacy_version': versions['confidentialite'],
                'photo': image,
            }, format='multipart')

        self.assert_refused(register, FOLDER)
        self.assertEqual(User.objects.count(), accounts)
        self.assertEqual(register(make_test_image()).status_code, 201)

    def test_refused_in_the_admin_keeps_the_current_photo(self):
        name = self.current()
        with self.captureOnCommitCallbacks(execute=True):
            self.assert_refused_in_admin(lambda image: self.admin_change(photo=image), FOLDER)
        self.assert_kept(name)

    def test_replaced_or_removed_file_is_deleted_after_the_commit_only(self):
        changes = {
            'api, remplacement': lambda: self.patch_photo(make_test_image(color=(0, 0, 255))),
            'api, retrait': lambda: self.patch_photo(None),
            'admin, remplacement': lambda: self.admin_change(photo=make_test_image(color=(0, 255, 0))),
            'admin, retrait': lambda: self.admin_change(**{'photo-clear': 'on'}),
        }
        for case, change in changes.items():
            with self.subTest(cas=case):
                if not self.current():
                    self.assertEqual(self.patch_photo(make_test_image()).status_code, 200)
                old = self.current()
                with self.captureOnCommitCallbacks() as callbacks:
                    self.assertIn(change().status_code, (200, 302))
                self.assertTrue(default_storage.exists(old))
                for callback in callbacks:
                    callback()
                self.assertFalse(default_storage.exists(old))
                new = self.current()
                self.assertEqual(bool(new), 'remplacement' in case)
                self.assertTrue(not new or default_storage.exists(new))

    def test_an_update_from_a_stale_session_never_brings_the_deleted_file_back(self):
        """Deux requêtes simultanées : la seconde a chargé le compte avant que la première ne change la photo."""
        writes = {
            'nom': lambda stale: self.api(stale).patch(reverse('user_me'), {'full_name': 'Marie K'}, format='json'),
            'mot de passe': lambda stale: self.api(stale).post(reverse('change_password'), {
                'old_password': 'ancien-mdp-Solide1', 'new_password': 'Nouveau-mdp-Solide2'}, format='json'),
        }
        for case, write in writes.items():
            with self.subTest(cas=case), self.captureOnCommitCallbacks(execute=True):
                stale = User.objects.get(pk=self.user.pk)
                self.assertEqual(self.patch_photo(make_test_image()).status_code, 200)
                name = self.current()
                response = write(stale)
                self.assertEqual(response.status_code, 200)
                self.assert_kept(name)
                if case == 'nom':  # la réponse désigne la photo actuelle, pas celle qui vient d'être effacée
                    self.assertTrue(response.json()['photo'].endswith(name), response.json()['photo'])

    def test_a_failed_decoding_is_logged_without_personal_data(self):
        """Fichier abîmé ou panne du serveur : le refus se ressemble, le journal permet de les distinguer."""
        damaged = make_test_image('marie-kabongo.png', fmt='PNG', exif=DAMAGED_EXIF)
        with self.assertLogs('apps.common.image_uploads', 'WARNING') as logs:
            self.assertEqual(self.patch_photo(damaged).status_code, 400)
        with mock.patch('apps.common.image_uploads.reencode_image', side_effect=MemoryError('marie-kabongo.png')), \
                self.assertLogs('apps.common.image_uploads', 'WARNING') as failure:
            self.assertEqual(self.patch_photo(make_test_image('marie-kabongo.jpg')).status_code, 400)
        self.assertIn('MemoryError', failure.output[0])
        self.assertNotIn('marie', ''.join(logs.output + failure.output).lower())

    def test_two_simultaneous_replacements_leave_a_single_file(self):
        stale = User.objects.get(pk=self.user.pk)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.patch_photo(make_test_image()).status_code, 200)
        first = self.current()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.patch_photo(make_test_image(), user=stale).status_code, 200)
        self.assertFalse(default_storage.exists(first))
        self.assertTrue(default_storage.exists(self.current()))

    def test_an_update_never_recreates_an_account_deleted_meanwhile(self):
        stale = User.objects.get(pk=self.user.pk)
        self.user.delete()
        response = self.api(stale).patch(reverse('user_me'), {'full_name': 'Fantôme'}, format='json')
        self.assertEqual(response.status_code, 401, response.content[:200])
        self.assertFalse(User.objects.filter(email='marie@example.com').exists())


class AccountDeletionPhotoTests(PhotoBase):
    """Tous les chemins de suppression existants : `delete()`, `QuerySet.delete()`, admin à l'unité et en masse. Il
    n'existe ni route « supprimer mon compte » ni commande."""

    def admin_page(self, user):
        return self.client.post(reverse('admin:identity_user_delete', args=[user.pk]), {'post': 'yes'})

    def admin_selection(self, user):
        return self.client.post(reverse('admin:identity_user_changelist'), {
            'action': 'delete_selected', '_selected_action': [str(user.pk)], 'post': 'yes'})

    PATHS = {
        'instance': lambda self, user: user.delete(),
        'QuerySet': lambda self, user: User.objects.filter(pk=user.pk).delete(),
        'admin, unité': admin_page,
        'admin, masse': admin_selection,
    }

    def test_the_photo_leaves_with_the_account_after_the_commit_only(self):
        for index, (path, delete) in enumerate(self.PATHS.items()):
            with self.subTest(chemin=path):
                user = self.account(f'compte{index}@example.com')
                name = user.photo.name
                with self.captureOnCommitCallbacks() as callbacks:
                    delete(self, user)
                self.assertFalse(User.objects.filter(pk=user.pk).exists())
                self.assertTrue(default_storage.exists(name))
                for callback in callbacks:
                    callback()
                self.assertFalse(default_storage.exists(name))
        self.assertTrue(default_storage.exists(self.current()))  # celle d'un autre compte reste

    def test_a_refused_deletion_keeps_the_photo(self):
        Sanction.objects.create(user=self.user, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        name = self.current()
        for path, delete in self.PATHS.items():
            with self.subTest(chemin=path), self.captureOnCommitCallbacks(execute=True):
                try:
                    with transaction.atomic():
                        delete(self, self.user)
                except services.OrganizationError:
                    pass
            self.assert_kept(name)

    def test_a_rolled_back_deletion_keeps_the_photo(self):
        name = self.current()
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError), transaction.atomic():
                User.objects.get(pk=self.user.pk).delete()
                raise RuntimeError('panne')
        self.assert_kept(name)

    def test_a_photo_changed_during_the_deletion_leaves_too(self):
        stale = User.objects.get(pk=self.user.pk)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.patch_photo(make_test_image()).status_code, 200)
        name = self.current()
        with self.captureOnCommitCallbacks(execute=True):
            stale.delete()
        self.assertFalse(default_storage.exists(name))

    def test_the_account_is_locked_before_its_photo_is_read(self):
        with CaptureQueriesContext(connection) as queries:
            self.user.delete()
        statements = [query['sql'] for query in queries.captured_queries]
        read = next(i for i, sql in enumerate(statements) if sql.startswith('SELECT') and '"identity_user"."photo"' in sql)
        locks = [i for i, sql in enumerate(statements) if sql.startswith('UPDATE "identity_user" SET "is_active"')]
        self.assertTrue(locks and locks[0] < read, statements[:read + 1])

    def test_a_storage_failure_is_logged_without_personal_data(self):
        with mock.patch.object(FileSystemStorage, 'delete', side_effect=OSError('disque')):
            with self.assertLogs('apps.common.image_uploads', 'ERROR') as logs:
                with self.captureOnCommitCallbacks(execute=True):
                    self.assertEqual(self.admin_page(self.user).status_code, 302)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertIn(str(self.user.pk), logs.output[0])
        self.assertNotIn('marie', logs.output[0].lower().split('traceback')[0])

    def test_the_cv_leaves_and_the_documents_of_the_organization_stay(self):
        """CV : donnée de la personne. Pièce KYC : pièce de l'organisation (ADR 0006, Q-CLI6 ; réponse client Q4), purgée
        par `purge_kyb_files` selon le réglage de conservation, jamais par la suppression d'un compte."""
        org = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
        owner = self.account('proprietaire@example.com')
        Membership.objects.create(organization=org, user=owner, role='OWNER')
        now = timezone.now()
        document = KycDocument.objects.create(
            organization=org, uploaded_by=self.user, document_type='PIECE_GERANT', file=ContentFile(b'piece', 'piece.pdf'))
        application = JobApplication.objects.create(
            offer=JobOffer.objects.create(
                organization_id=org.pk, title='Menuisier', contract_type='CDI', description='Atelier', deadline=now),
            candidate_id=self.user.pk, cv=ContentFile(b'%PDF-1.4', 'cv.pdf'), applied_at=now, consent_at=now,
            consent_version='v1')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.admin_page(self.user).status_code, 302)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertFalse(JobApplication.objects.filter(pk=application.pk).exists())
        self.assertFalse(application.cv.storage.exists(application.cv.name))
        document.refresh_from_db()
        self.assertIsNone(document.uploaded_by)
        self.assertTrue(document.file.storage.exists(document.file.name))

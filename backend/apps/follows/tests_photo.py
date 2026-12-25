"""BUG-PHOTO : photo d'une publication refusée en 400, fichier effacé avec la publication ou avec la photo."""
from unittest import mock

from django.core.files.storage import FileSystemStorage, default_storage
from django.urls import reverse

from apps.common.factories import make_test_image
from apps.common.testing_images import REFUSED_IMAGES, RefusedImagesMixin
from apps.identity.models import User

from .models import Post
from .tests import Base, posts_url


class PostPhotoTests(RefusedImagesMixin, Base):
    """L'API crée et supprime une publication ; seul l'admin peut en changer la photo."""

    def setUp(self):
        super().setUp()
        self.api = self.as_user(self.owner)
        self.api.raise_request_exception = False  # une erreur serveur se lit comme un 500, pas comme une exception

    def send(self, image):
        return self.api.post(
            posts_url(self.org.pk), {'body': 'Nouvelle collection disponible !', 'image': image}, format='multipart')

    def post_with_photo(self):
        response = self.send(make_test_image())
        self.assertEqual(response.status_code, 201, response.content)
        post = Post.objects.get(pk=response.json()['id'])
        return post, post.image.name

    def delete(self, post):
        return self.api.delete(reverse('organization_post_detail', args=[self.org.pk, post.pk]))

    def test_refused_at_creation(self):
        self.assert_refused(self.send, 'org_posts')
        self.assertEqual(Post.objects.count(), 0)

    def test_a_right_is_checked_before_the_photo_is_decoded(self):
        invalid = REFUSED_IMAGES['tronquée'][0]
        for user, code in ((self.fan, 'DENY_RELATION'), (self.analyst, 'DENY_PERMISSION')):
            with mock.patch('apps.common.image_uploads.reencode_image') as decode:
                response = self.as_user(user).post(
                    posts_url(self.org.pk), {'body': 'Texte valide', 'image': invalid()}, format='multipart')
            self.assertEqual((response.status_code, response.json()['code']), (403, code))
            decode.assert_not_called()

    def test_deleted_post_takes_its_file_away_after_the_commit_only(self):
        (post, name), (_, other) = self.post_with_photo(), self.post_with_photo()
        with self.captureOnCommitCallbacks() as callbacks:
            self.assertEqual(self.delete(post).status_code, 204)
        self.assertTrue(default_storage.exists(name))
        for callback in callbacks:
            callback()
        self.assertFalse(default_storage.exists(name))
        self.assertTrue(default_storage.exists(other))

    def test_a_failed_deletion_of_the_file_is_logged(self):
        post, _ = self.post_with_photo()
        with mock.patch.object(FileSystemStorage, 'delete', side_effect=OSError('disque')):
            with self.assertLogs('apps.common.image_uploads', 'ERROR') as logs:
                with self.captureOnCommitCallbacks(execute=True):
                    self.assertEqual(self.delete(post).status_code, 204)
        self.assertIn(str(post.pk), logs.output[0])
        self.assertEqual(Post.objects.count(), 0)

    def admin_change(self, post, **change):
        data = {'context_type': post.context_type, 'context_id': post.context_id, 'author_id': post.author_id,
                'body': post.body, **change}
        return self.client.post(reverse('admin:follows_post_change', args=[post.pk]), data, format='multipart')

    def login_to_the_admin(self):
        self.client.force_login(User.objects.create_superuser(email='adm@example.com', password='x', full_name='Admin'))
        self.client.raise_request_exception = False

    def test_refused_in_the_admin_keeps_the_current_photo(self):
        self.login_to_the_admin()
        post, name = self.post_with_photo()
        with self.captureOnCommitCallbacks(execute=True):
            self.assert_refused_in_admin(lambda image: self.admin_change(post, image=image), 'org_posts')
        post.refresh_from_db()
        self.assertEqual(post.image.name, name)
        self.assertTrue(default_storage.exists(name))

    def test_photo_replaced_or_cleared_in_the_admin(self):
        self.login_to_the_admin()
        for change, remains in (({'image': make_test_image(color=(0, 0, 255))}, True), ({'image-clear': 'on'}, False)):
            post, name = self.post_with_photo()
            with self.captureOnCommitCallbacks(execute=True):
                response = self.admin_change(post, **change)
            self.assertEqual(response.status_code, 302, response.content[:300])
            post.refresh_from_db()
            self.assertEqual(bool(post.image), remains)
            self.assertFalse(default_storage.exists(name))

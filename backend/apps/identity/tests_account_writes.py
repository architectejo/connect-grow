"""SEC-ADMIN-COMPTE : une requête déjà chargée ne rétablit ni un compte supprimé ni des droits retirés entre-temps.

La concurrence est simulée sur une seule connexion : soit la requête garde un compte lu avant l'autre écriture (`stale`),
soit l'autre écriture a lieu pendant la validation du mot de passe, donc entre la lecture et l'enregistrement."""
from unittest import mock

from django.contrib.auth import password_validation
from django.contrib.auth.models import Group, Permission
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.test import Client, TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from apps.common.factories import make_test_image
from apps.moderation.models import AuditLog

from .admin import UserAdmin
from .models import OtpCode, User

OLD, NEW = 'ancien-mdp-Solide1', 'Nouveau-mdp-Solide2'
PHONE = '+243811111111'
DELETED = {'detail': "Ce compte n'existe plus.", 'code': 'user_not_found'}


class AccountWriteBase(TestCase):
    def setUp(self):
        cache.clear()
        self.staff = User.objects.create_user(
            email='agent@example.com', password=OLD, full_name='Agent Kabongo', phone=PHONE, is_staff=True)
        self.staff.user_permissions.add(
            *Permission.objects.filter(content_type__app_label='identity', codename__in=['view_user', 'change_user']))

    def open_sessions(self, user):
        return OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True).count()

    def withdraw_rights(self):
        User.objects.filter(pk=self.staff.pk).update(is_active=False, is_staff=False, is_superuser=False)

    def rights(self, user=None):
        return User.objects.values_list('is_active', 'is_staff', 'is_superuser').get(pk=(user or self.staff).pk)

    def assertPasswordAudited(self, source):
        entry = AuditLog.objects.get(action='PASSWORD_CHANGED')
        self.assertEqual((entry.actor_id, entry.target_id, entry.details), (self.staff.pk, self.staff.pk, f'source={source}'))


class AdminPasswordPageTests(AccountWriteBase):
    """`/admin/password_change/`. Il n'existe pas de page pour changer le mot de passe d'un autre compte."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)

    def change(self, meanwhile=None):
        """Poste la page ; `meanwhile` agit entre la lecture du compte et l'enregistrement."""
        validate = password_validation.validate_password

        def validate_after(*args, **kwargs):
            if meanwhile is not None:
                meanwhile()
            return validate(*args, **kwargs)

        with mock.patch.object(password_validation, 'validate_password', validate_after):
            return self.client.post(
                reverse('admin:password_change'), {'old_password': OLD, 'new_password1': NEW, 'new_password2': NEW})

    def test_change_closes_every_other_session_and_is_audited(self):
        RefreshToken.for_user(self.staff)
        other = Client()
        other.force_login(self.staff)
        self.assertRedirects(self.change(), reverse('admin:password_change_done'))
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password(NEW))
        self.assertEqual(self.open_sessions(self.staff), 0)
        self.assertEqual(self.client.get(reverse('admin:index')).status_code, 200)  # la session en cours continue
        self.assertEqual(other.get(reverse('admin:index')).status_code, 302)
        self.assertPasswordAudited('admin')

    def test_the_page_keeps_the_admin_layout_and_refuses_a_wrong_password(self):
        page = self.client.get(reverse('admin:password_change'))
        self.assertContains(page, 'id="logout-form"')
        response = self.client.post(
            reverse('admin:password_change'), {'old_password': 'faux', 'new_password1': NEW, 'new_password2': NEW})
        self.assertEqual(list(response.context['form'].errors), ['old_password'])
        self.assertFalse(AuditLog.objects.filter(action='PASSWORD_CHANGED').exists())
        self.assertEqual(Client().get(reverse('admin:password_change')).status_code, 302)  # connexion exigée

    def test_rights_withdrawn_meanwhile_are_not_restored(self):
        self.change(meanwhile=self.withdraw_rights)
        self.assertEqual(self.rights(), (False, False, False))

    def test_a_photo_changed_meanwhile_is_kept(self):
        self.change(meanwhile=lambda: User.objects.filter(pk=self.staff.pk).update(photo='profile_photos/nouvelle.jpg'))
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.photo.name, 'profile_photos/nouvelle.jpg')

    def test_an_account_deleted_meanwhile_is_not_recreated(self):
        response = self.change(meanwhile=lambda: User.objects.filter(pk=self.staff.pk).delete())
        self.assertFalse(User.objects.filter(email='agent@example.com').exists())
        self.assertRedirects(response, reverse('admin:login'))
        self.assertIn("Ce compte n'existe plus.", [str(m) for m in get_messages(response.wsgi_request)])


class ApiPasswordTests(AccountWriteBase):
    def api(self, user=None):
        client = APIClient(raise_request_exception=False)
        if user is not None:
            client.force_authenticate(user)
        return client

    def change(self, user):
        return self.api(user).post(
            reverse('change_password'), {'old_password': OLD, 'new_password': NEW}, format='json')

    def test_change_closes_every_session_and_is_audited(self):
        RefreshToken.for_user(self.staff)
        self.assertEqual(self.change(self.staff).status_code, 200)
        self.assertEqual(self.open_sessions(self.staff), 0)
        self.assertPasswordAudited('api')

    def test_change_on_an_account_deleted_meanwhile_is_a_401(self):
        stale = User.objects.get(pk=self.staff.pk)
        self.staff.delete()
        response = self.change(stale)
        self.assertEqual((response.status_code, response.json()), (401, DELETED))
        self.assertFalse(User.objects.filter(email='agent@example.com').exists())

    def reset(self, meanwhile=lambda: None):
        """Réinitialisation par code ; `meanwhile` agit pendant le dernier contrôle du mot de passe."""
        from . import views
        _, code = OtpCode.issue(PHONE, OtpCode.PURPOSE_PASSWORD_RESET)
        validate = views.validate_new_password

        def validate_after(password, user=None):
            if user is not None:
                meanwhile()
            return validate(password, user)

        with mock.patch.object(views, 'validate_new_password', validate_after):
            return self.api().post(
                reverse('password_reset_confirm'), {'phone': PHONE, 'code': code, 'new_password': NEW}, format='json')

    def test_reset_closes_every_session_and_is_audited(self):
        RefreshToken.for_user(self.staff)
        self.assertEqual(self.reset().status_code, 200)
        self.assertEqual(self.open_sessions(self.staff), 0)
        self.assertPasswordAudited('reset')

    def test_reset_on_an_account_deleted_meanwhile_is_a_401(self):
        response = self.reset(meanwhile=lambda: User.objects.filter(pk=self.staff.pk).delete())
        self.assertEqual((response.status_code, response.json()), (401, DELETED))
        self.assertFalse(AuditLog.objects.filter(action='PASSWORD_CHANGED').exists())


class UserAdminConcurrencyTests(AccountWriteBase):
    """Fiche d'un compte dans l'admin, ouverte par un superutilisateur pendant qu'un autre agit."""

    CHANGED = "Les droits de ce compte ont changé depuis l'affichage de la page : rien n'a été enregistré. Vérifiez-les, puis recommencez."
    GONE = "Ce compte vient d'être supprimé : rien n'a été enregistré."

    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser(email='root@example.com', password=OLD, full_name='Root'))
        self.group = Group.objects.create(name='Équipe test')
        self.staff.groups.add(self.group)
        self.url = reverse('admin:identity_user_change', args=[self.staff.pk])

    def page(self):
        """Champs tels que le navigateur les renverrait depuis la page affichée."""
        form = self.client.get(self.url).context['adminform'].form
        data = {}
        for name in form.fields:
            value = form[name].value()
            if isinstance(value, (list, tuple)):
                data[name] = [getattr(item, 'pk', item) for item in value]
            elif value is True:
                data[name] = 'on'
            elif value and name != 'photo':
                data[name] = value
        return data

    def post(self, data, stale=None, **change):
        """`stale` : la requête travaille sur un compte lu avant l'autre écriture."""
        with mock.patch.object(UserAdmin, 'get_object', return_value=stale) if stale else mock.MagicMock(), \
                self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url, {**data, **change})

    def assertRefused(self, response, target, message):
        self.assertRedirects(response, target)  # suit la redirection : le message est affiché, donc consommé
        self.assertEqual([str(m) for m in get_messages(response.wsgi_request)], [message])

    def test_only_the_changed_fields_are_written(self):
        data, stale = self.page(), User.objects.get(pk=self.staff.pk)
        User.objects.filter(pk=self.staff.pk).update(email='nouveau@example.com', phone='+243822222222')
        response = self.post(data, stale, full_name='Agent Renommé')
        self.assertRedirects(response, reverse('admin:identity_user_changelist'))
        self.staff.refresh_from_db()
        self.assertEqual(
            (self.staff.full_name, self.staff.email, self.staff.phone),
            ('Agent Renommé', 'nouveau@example.com', '+243822222222'))
        self.assertEqual(list(self.staff.groups.all()), [self.group])
        self.assertEqual(
            AuditLog.objects.get(action='USER_ADMIN_CHANGED').details, 'Champs modifiés : full_name')

    def test_rights_are_still_managed_by_a_superuser(self):
        data = self.page()
        data.pop('is_staff')
        data.pop('groups')
        self.assertEqual(self.post(data, is_superuser='on').status_code, 302)
        self.assertEqual(self.rights(), (True, False, True))
        self.assertFalse(self.staff.groups.exists())

    def test_rights_withdrawn_during_the_request_are_not_restored(self):
        data, stale = self.page(), User.objects.get(pk=self.staff.pk)
        self.withdraw_rights()
        self.assertRefused(self.post(data, stale, full_name='Renommé'), self.url, self.CHANGED)
        self.assertEqual(self.rights(), (False, False, False))
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.full_name, 'Agent Kabongo')

    def test_rights_withdrawn_since_the_page_was_displayed_are_not_restored(self):
        """La page affichée garde les anciennes cases cochées : les renvoyer ne redonne pas les droits."""
        permission = self.staff.user_permissions.first()
        withdrawals = {
            'compte désactivé, plus membre du personnel': self.withdraw_rights,
            'groupe retiré': lambda: self.staff.groups.clear(),
            'permission retirée': lambda: self.staff.user_permissions.remove(permission),
        }
        for case, withdraw in withdrawals.items():
            with self.subTest(case):
                data = self.page()
                withdraw()
                rights = self.rights()
                self.assertRefused(self.post(data, full_name='Renommé'), self.url, self.CHANGED)
                self.assertEqual(self.rights(), rights)
        self.assertFalse(self.staff.groups.exists())
        self.assertNotIn(permission, self.staff.user_permissions.all())

    def test_a_post_without_the_displayed_rights_does_not_bypass_the_check(self):
        data, stale = self.page(), User.objects.get(pk=self.staff.pk)
        for value in (None, ''):
            with self.subTest(rights_seen=value):
                data.pop('rights_seen', None)
                sent = data if value is None else {**data, 'rights_seen': value}
                User.objects.filter(pk=self.staff.pk).update(is_active=True, is_staff=True)
                self.withdraw_rights()
                # Page affichée avant le retrait : ses cases cochées rendraient les droits.
                self.assertRefused(self.post(sent), self.url, self.CHANGED)
                # Retrait pendant la requête, qui ne change aucun droit elle-même.
                self.assertRefused(self.post(sent, stale, full_name='Renommé'), self.url, self.CHANGED)
                self.assertEqual(self.rights(), (False, False, False))
        self.assertEqual(User.objects.get(pk=self.staff.pk).full_name, 'Agent Kabongo')
        # Sans retrait concurrent et sans toucher aux droits, l'envoi est accepté.
        self.post(self.page(), full_name='Renommé')
        self.assertEqual(User.objects.get(pk=self.staff.pk).full_name, 'Renommé')

    def test_an_account_deleted_meanwhile_is_not_recreated(self):
        data, stale = self.page(), User.objects.get(pk=self.staff.pk)
        User.objects.filter(pk=self.staff.pk).delete()
        response = self.post(data, stale, full_name='Fantôme')
        self.assertFalse(User.objects.filter(pk=self.staff.pk).exists())
        self.assertRefused(response, reverse('admin:identity_user_changelist'), self.GONE)

    def test_a_photo_changed_meanwhile_is_kept_or_replaced_without_a_leftover(self):
        for case, change in {'autre champ': {}, 'photo': {'photo': make_test_image(color=(0, 255, 0))}}.items():
            with self.subTest(case):
                data, stale = self.page(), User.objects.get(pk=self.staff.pk)
                fresh = User.objects.get(pk=self.staff.pk)
                fresh.photo = make_test_image()
                fresh.save(update_fields=['photo'])
                self.assertEqual(self.post(data, stale, full_name=f'Nom {case}', **change).status_code, 302)
                self.staff.refresh_from_db()
                self.assertTrue(default_storage.exists(self.staff.photo.name))
                self.assertEqual(default_storage.exists(fresh.photo.name), not change)
                self.assertEqual(self.staff.photo.name == fresh.photo.name, not change)

    def test_a_staff_member_who_can_only_view_sees_no_technical_field(self):
        viewer = User.objects.create_user(email='lecteur@example.com', password=OLD, full_name='Lecteur', is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename='view_user', content_type__app_label='identity'))
        self.client.force_login(viewer)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'rights_seen')

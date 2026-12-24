from datetime import timedelta
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.moderation.models import AuditLog

from .admin import KycDocumentAdmin, OrganizationAdmin, UserAdmin
from .models import (
    ContactConsent, KycDocument, LegalAcceptance, Membership, Organization, PrimaryAdminNomination, ProviderProfile, User,
)


def make_admin_user(email, *, superuser=False, perms=()):
    user = User.objects.create_user(email=email, password='x', full_name='Admin', is_staff=True, is_superuser=superuser)
    for codename in perms:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return user


class UserAdminHardeningTests(TestCase):
    def request_for(self, user):
        request = RequestFactory().get('/')
        request.user = user
        return request

    def test_non_superuser_cannot_edit_privilege_fields_or_password(self):
        staff = make_admin_user('adm@example.com', perms=['view_user', 'change_user'])
        readonly = UserAdmin(User, admin.site).get_readonly_fields(self.request_for(staff))
        for field in ('password', 'is_superuser', 'is_staff', 'groups', 'user_permissions'):
            self.assertIn(field, readonly)

    def test_superuser_can_manage_privileges_but_password_stays_readonly(self):
        root = make_admin_user('root@example.com', superuser=True)
        readonly = UserAdmin(User, admin.site).get_readonly_fields(self.request_for(root))
        self.assertIn('password', readonly)
        self.assertNotIn('is_superuser', readonly)

    def test_change_form_does_not_expose_privilege_inputs_to_a_staff_with_change_permission(self):
        staff = make_admin_user('adm@example.com', perms=['view_user', 'change_user'])
        target = User.objects.create_user(email='t@example.com', password='x', full_name='T')
        self.client.force_login(staff)
        response = self.client.get(reverse('admin:identity_user_change', args=[target.pk]))
        self.assertEqual(response.status_code, 200)
        fields = response.context['adminform'].form.fields
        for field in ('password', 'is_superuser', 'is_staff', 'groups', 'user_permissions'):
            self.assertNotIn(field, fields)

    def test_staff_cannot_promote_themselves_by_posting_privilege_fields(self):
        staff = make_admin_user('adm@example.com', perms=['view_user', 'change_user'])
        self.client.force_login(staff)
        self.client.post(reverse('admin:identity_user_change', args=[staff.pk]), {
            'full_name': 'Admin', 'email': 'adm@example.com',
            'is_active': 'on', 'is_superuser': 'on', 'is_staff': 'on', 'password': 'pbkdf2_sha256$x',
        })
        staff.refresh_from_db()
        self.assertFalse(staff.is_superuser)
        self.assertNotEqual(staff.password, 'pbkdf2_sha256$x')

    def test_admin_change_is_audited_and_add_is_disabled(self):
        staff = make_admin_user('adm@example.com', perms=['view_user', 'change_user'])
        target = User.objects.create_user(email='t@example.com', password='x', full_name='T')
        self.client.force_login(staff)
        self.client.post(reverse('admin:identity_user_change', args=[target.pk]), {
            'full_name': 'Renommé', 'email': 't@example.com', 'is_active': 'on',
        })
        target.refresh_from_db()
        self.assertEqual(target.full_name, 'Renommé')
        self.assertTrue(AuditLog.objects.filter(action='USER_ADMIN_CHANGED', actor=staff).exists())
        self.assertFalse(UserAdmin(User, admin.site).has_add_permission(self.request_for(staff)))

    def test_bulk_and_single_deletions_are_audited_per_account(self):
        staff = make_admin_user('adm@example.com', perms=['view_user', 'delete_user'])
        victims = [User.objects.create_user(email=f'v{i}@example.com', password='x', full_name='V') for i in range(3)]
        ids = [str(v.pk) for v in victims]
        model_admin = UserAdmin(User, admin.site)
        request = self.request_for(staff)
        model_admin.delete_queryset(request, User.objects.filter(pk__in=[v.pk for v in victims[:2]]))
        model_admin.delete_model(request, victims[2])
        logged = set(AuditLog.objects.filter(action='USER_ADMIN_DELETED', actor=staff).values_list('target_id', flat=True))
        self.assertEqual({str(i) for i in logged}, set(ids))
        self.assertEqual(User.objects.filter(pk__in=ids).count(), 0)

    def test_standard_roles_cannot_change_users_or_edit_kyc(self):
        call_command('setup_roles', verbosity=0)
        for name in ('Modérateur', 'Administrateur'):
            codenames = set(Group.objects.get(name=name).permissions.values_list('codename', flat=True))
            self.assertNotIn('change_user', codenames, name)
            self.assertNotIn('change_kycdocument', codenames, name)
            self.assertNotIn('change_organization', codenames, name)
            self.assertIn('review_kycdocument', codenames, name)

    def test_roles_have_the_organization_permissions_of_the_adr_and_nothing_of_the_old_model(self):
        """ADR 0006, 11.4 : l'administrateur voit les organisations et peut les suspendre/réactiver (dont celles
        converties en SUSPENDED) ; le modérateur n'a aucune permission sur les organisations ; aucune permission de
        l'ancien profil entreprise n'existe plus."""
        call_command('setup_roles', verbosity=0)
        admin_codes = set(Group.objects.get(name='Administrateur').permissions.values_list('codename', flat=True))
        moderator_codes = set(Group.objects.get(name='Modérateur').permissions.values_list('codename', flat=True))
        for codename in ('view_organization', 'impose_organizationrestriction', 'lift_organizationrestriction',
                         'view_restrictioncategory', 'view_membership', 'view_identitysettings',
                         'change_identitysettings', 'change_organizationdocumentrequirement'):
            self.assertIn(codename, admin_codes, codename)
        for codename in ('change_organization', 'add_organization', 'delete_organization', 'change_membership',
                         'add_membership', 'delete_membership'):
            self.assertNotIn(codename, admin_codes, codename)
        self.assertFalse({c for c in moderator_codes if c.endswith(('_organization', '_membership', '_identitysettings'))})
        staff = make_admin_user('chef@example.com')
        staff.groups.add(Group.objects.get(name='Administrateur'))
        staff = User.objects.get(pk=staff.pk)
        self.assertTrue(staff.has_perm('identity.impose_organizationrestriction'))
        moderator = make_admin_user('modo@example.com')
        moderator.groups.add(Group.objects.get(name='Modérateur'))
        self.assertFalse(User.objects.get(pk=moderator.pk).has_perm('identity.impose_organizationrestriction'))
        self.assertFalse(Permission.objects.filter(codename__endswith='businessprofile').exists())
        self.assertFalse(Permission.objects.filter(codename__endswith='businessprofilecategory').exists())


class AccountDeletionCascadeTests(TestCase):
    """Suppression d'un compte par l'admin quand des lignes en lecture seule partent avec lui (ECA-04c)."""

    def setUp(self):
        self.root = make_admin_user('root@example.com', superuser=True)
        self.client.force_login(self.root)

    def account(self, email='vendeur@example.com'):
        user = User.objects.create_user(email=email, password='x', full_name='Vendeur')
        ContactConsent.objects.create(
            user=user, channel=ContactConsent.CHANNEL_CALL, is_granted=True, text_version='v1', phone_last4='0001',
            granted_at=timezone.now(),
        )
        LegalAcceptance.objects.create(user=user, document='cgu', version='2026-12-v1')
        return user

    def delete_page(self, user):
        return self.client.post(reverse('admin:identity_user_delete', args=[user.pk]), {'post': 'yes'})

    def delete_selected(self, users):
        return self.client.post(reverse('admin:identity_user_changelist'), {
            'action': 'delete_selected', '_selected_action': [str(user.pk) for user in users], 'post': 'yes',
        })

    def test_page_deletes_an_account_with_contact_consents(self):
        user = self.account()
        confirmation = self.client.get(reverse('admin:identity_user_delete', args=[user.pk]))
        self.assertEqual(confirmation.status_code, 200)
        self.assertFalse(confirmation.context['perms_lacking'])
        self.assertEqual(self.delete_page(user).status_code, 302)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
        self.assertFalse(ContactConsent.objects.exists())
        self.assertEqual(AuditLog.objects.filter(action='USER_ADMIN_DELETED', actor=self.root).count(), 1)

    def test_bulk_action_deletes_accounts_with_contact_consents(self):
        users = [self.account(f'vendeur{i}@example.com') for i in range(2)]
        self.assertEqual(self.delete_selected(users).status_code, 302)
        self.assertFalse(User.objects.filter(pk__in=[user.pk for user in users]).exists())
        self.assertFalse(ContactConsent.objects.exists())
        self.assertEqual(AuditLog.objects.filter(action='USER_ADMIN_DELETED', actor=self.root).count(), 2)

    def test_a_provider_profile_blocks_the_deletion_while_its_obligations_are_not_checked(self):
        """Billets vendus et abonnés payants d'un prestataire ne sont pas contrôlés par `assert_account_removable` : tant
        que c'est le cas, son compte n'est pas supprimable par l'admin."""
        users = [self.account(f'prestataire{i}@example.com') for i in range(2)]
        for user in users:
            ProviderProfile.objects.create(user=user, display_name='Prestataire')
        confirmation = self.client.get(reverse('admin:identity_user_delete', args=[users[0].pk]))
        self.assertEqual(set(confirmation.context['perms_lacking']), {ProviderProfile._meta.verbose_name})
        self.assertEqual(self.delete_page(users[0]).status_code, 403)
        self.assertEqual(self.delete_selected(users).status_code, 403)
        self.assertEqual(User.objects.filter(pk__in=[user.pk for user in users]).count(), 2)
        self.assertEqual(ProviderProfile.objects.count(), 2)
        self.assertEqual(ContactConsent.objects.count(), 2)

    def test_direct_deletion_of_a_consent_or_a_provider_profile_stays_refused(self):
        user = self.account()
        consent = user.contact_consents.get()
        profile = ProviderProfile.objects.create(user=user, display_name='Prestataire')
        for name, pk in (('contactconsent', consent.pk), ('providerprofile', profile.pk)):
            response = self.client.post(reverse(f'admin:identity_{name}_delete', args=[pk]), {'post': 'yes'})
            self.assertEqual(response.status_code, 403, name)
        self.assertTrue(ContactConsent.objects.filter(pk=consent.pk).exists())
        self.assertTrue(ProviderProfile.objects.filter(pk=profile.pk).exists())

    def test_the_delete_permission_on_the_account_is_still_required(self):
        user = self.account()
        self.client.force_login(make_admin_user('lecteur@example.com', perms=['view_user', 'change_user']))
        self.assertEqual(self.delete_page(user).status_code, 403)
        self.delete_selected([user])
        self.assertTrue(User.objects.filter(pk=user.pk).exists())
        self.assertTrue(ContactConsent.objects.filter(user=user).exists())
        self.client.force_login(make_admin_user('gestion@example.com', perms=['view_user', 'delete_user']))
        self.assertEqual(self.delete_page(user).status_code, 302)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_account_guard_is_still_enforced(self):
        """`assert_account_removable` : une sanction en cours interdit la suppression, à l'unité comme en masse."""
        from apps.moderation.models import Sanction

        user = self.account()
        Sanction.objects.create(user=user, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        self.assertEqual(self.delete_page(user).status_code, 302)
        self.delete_selected([user])
        self.assertTrue(User.objects.filter(pk=user.pk).exists())
        self.assertTrue(ContactConsent.objects.filter(user=user).exists())
        self.assertFalse(AuditLog.objects.filter(action='USER_ADMIN_DELETED').exists())
        self.assertTrue(AuditLog.objects.filter(action='USER_ADMIN_DELETE_REFUSED', details='code=blocking_sanction').exists())

    def perms_lacking(self, user):
        response = self.client.get(reverse('admin:identity_user_delete', args=[user.pk]))
        self.assertEqual(response.status_code, 200)
        return set(response.context['perms_lacking'])

    def test_debt_a_membership_blocks_the_deletion_even_after_leaving(self):
        """DETTE suivie dans L1-18, pas un comportement voulu : l'ADR 0006 §17.5 point 1 prévoit qu'un compte soit
        supprimable après avoir quitté ses organisations, mais la ligne `REVOKED` conservée au départ bloque encore. À
        inverser quand L1-18 traitera l'historique d'équipe."""
        organization = Organization.objects.create(name='Ma Boutique', org_type='ENTREPRISE')
        users = [self.account(f'membre{i}@example.com') for i in range(2)]
        for user, status in zip(users, (Membership.STATUS_ACTIVE, Membership.STATUS_REVOKED)):
            Membership.objects.create(organization=organization, user=user, role='EDITOR', status=status)
            self.assertEqual(self.perms_lacking(user), {Membership._meta.verbose_name}, status)
            self.assertEqual(self.delete_page(user).status_code, 403, status)
        self.assertEqual(self.delete_selected(users).status_code, 403)
        self.assertEqual(Membership.objects.filter(user__in=users).count(), 2)

    def test_a_primary_admin_nomination_blocks_the_deletion_by_itself(self):
        """Décision de l'équipe Vérification, à conserver : elle bloquerait encore si `Membership` ne bloquait plus."""
        organization = Organization.objects.create(name='Ma Boutique', org_type='ENTREPRISE')
        nominee = self.account('nomme@example.com')
        PrimaryAdminNomination.objects.create(
            organization=organization, target_user=nominee, kind=PrimaryAdminNomination.KIND_PROMOTE,
            target_membership=Membership.objects.create(organization=organization, user=nominee, role='ADMIN'),
            expires_at=timezone.now() + timedelta(days=7),
        )
        unblocked = (*UserAdmin.CASCADE_WITH_ACCOUNT, Membership)
        with mock.patch.object(UserAdmin, 'CASCADE_WITH_ACCOUNT', unblocked):
            self.assertEqual(self.perms_lacking(nominee), {PrimaryAdminNomination._meta.verbose_name})
            self.assertEqual(self.delete_page(nominee).status_code, 403)
            self.assertEqual(self.delete_selected([nominee]).status_code, 403)
        self.assertEqual(PrimaryAdminNomination.objects.count(), 1)

    def test_staff_without_the_delete_permission_learns_nothing_about_a_sanction(self):
        """Le droit de suppression est contrôlé avant `assert_account_removable` : même refus pour un compte sanctionné
        et pour un compte ordinaire, sans message ni trace de refus de la garde."""
        from apps.moderation.models import Sanction

        ordinary, sanctioned = self.account('ordinaire@example.com'), self.account('sanctionne@example.com')
        Sanction.objects.create(user=sanctioned, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        staff = make_admin_user('lecteur@example.com', perms=['view_user', 'change_user'])
        self.client.force_login(staff)
        for user in (ordinary, sanctioned):
            self.assertEqual(self.delete_page(user).status_code, 403, user.email)
        bulk = [self.delete_selected([user]) for user in (ordinary, sanctioned)]
        self.assertEqual(bulk[0].status_code, bulk[1].status_code)
        page = self.client.get(reverse('admin:identity_user_changelist'))
        self.assertNotIn('sanction en cours', ' '.join(str(message) for message in page.context['messages']))
        # Méthodes appelées par l'admin : même contrôle, quel que soit le chemin.
        request = RequestFactory().post('/')
        request.user = staff
        model_admin = UserAdmin(User, admin.site)
        with self.assertRaises(PermissionDenied):
            model_admin.delete_queryset(request, User.objects.filter(pk=sanctioned.pk))
        with self.assertRaises(PermissionDenied):
            model_admin.delete_model(request, sanctioned)
        self.assertFalse(AuditLog.objects.filter(action='USER_ADMIN_DELETE_REFUSED').exists())
        self.assertEqual(User.objects.filter(pk__in=[ordinary.pk, sanctioned.pk]).count(), 2)


class IdentitySettingsAuditTests(TestCase):
    def test_a_change_of_the_kyb_retention_is_journaled_with_old_and_new_values(self):
        from .models import IdentitySettings

        staff = make_admin_user('adm@example.com', perms=['view_identitysettings', 'change_identitysettings'])
        settings_row = IdentitySettings.get_solo()
        old = settings_row.kyb_file_retention_days
        self.client.force_login(staff)
        data = {
            'max_memberships_hard_limit': settings_row.max_memberships_hard_limit,
            'max_categories_per_context': settings_row.max_categories_per_context,
            'kyb_file_retention_days': old + 30, 'staff_step_up_minutes': settings_row.staff_step_up_minutes,
            'invitation_ttl_days': settings_row.invitation_ttl_days,
            'max_pending_invitations': settings_row.max_pending_invitations,
            'invitation_history_days': settings_row.invitation_history_days,
            'admin_invitation_confirmation_hours': settings_row.admin_invitation_confirmation_hours,
            'primary_admin_nomination_ttl_days': settings_row.primary_admin_nomination_ttl_days,
            'primary_admin_review_ttl_days': settings_row.primary_admin_review_ttl_days,
            'dormancy_after_days': settings_row.dormancy_after_days,
            'closure_delay_days': settings_row.closure_delay_days,
            'orphan_restrict_after_days': settings_row.orphan_restrict_after_days,
            'orphan_archive_after_days': settings_row.orphan_archive_after_days,
            'restoration_request_ttl_days': settings_row.restoration_request_ttl_days, 'name_change_request_ttl_days': settings_row.name_change_request_ttl_days,
            'org_creation_review_window_days': settings_row.org_creation_review_window_days,
            'org_creation_review_threshold': settings_row.org_creation_review_threshold,
            'org_creation_review_max_pending': settings_row.org_creation_review_max_pending,
        }
        if settings_row.org_phone_channels_enabled:
            data['org_phone_channels_enabled'] = 'on'
        response = self.client.post(reverse('admin:identity_identitysettings_change', args=[settings_row.pk]), data)
        self.assertEqual(response.status_code, 302, getattr(response, 'context', None) and response.context['adminform'].form.errors)
        entry = AuditLog.objects.get(action='SETTINGS_CHANGED', actor=staff)
        self.assertIn('kyb_file_retention_days', entry.details)
        self.assertIn(str(old), entry.details)
        self.assertIn(str(old + 30), entry.details)


class KycAdminHardeningTests(TestCase):
    def setUp(self):
        owner = User.objects.create_user(email='biz@example.com', password='x', full_name='B')
        self.organization = Organization.objects.create(name='Ma Boutique', org_type='ENTREPRISE')
        Membership.objects.create(organization=self.organization, user=owner, role='OWNER')
        self.doc = KycDocument.objects.create(organization=self.organization, uploaded_by=owner, document_type='RCCM')
        self.staff = make_admin_user(
            'adm@example.com', perms=['view_kycdocument', 'change_kycdocument', 'delete_kycdocument',
                                      'add_kycdocument', 'review_kycdocument', 'view_organization', 'change_organization'],
        )

    def request(self):
        request = RequestFactory().get('/')
        request.user = self.staff
        return request

    def test_kyc_admin_is_read_only_and_never_shows_the_file(self):
        model_admin = KycDocumentAdmin(KycDocument, admin.site)
        request = self.request()
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, self.doc))
        self.assertFalse(model_admin.has_delete_permission(request, self.doc))
        self.assertIn('file', model_admin.exclude)
        for field in ('status', 'reviewed_by', 'reviewed_at', 'rejection_reason'):
            self.assertIn(field, model_admin.readonly_fields)
        self.client.force_login(self.staff)
        response = self.client.get(reverse('admin:identity_kycdocument_change', args=[self.doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'name="file"', response.content)
        self.assertNotIn(b'private_media', response.content)

    def test_kyc_status_cannot_be_forged_through_the_admin(self):
        self.client.force_login(self.staff)
        self.client.post(reverse('admin:identity_kycdocument_change', args=[self.doc.pk]), {'status': 'VALIDE'})
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, KycDocument.STATUS_EN_ATTENTE)

    def test_verification_cannot_be_set_by_hand_through_the_organization_admin(self):
        """Règle 3 : l'admin d'une organisation est en lecture seule ; la vérification découle des pièces `VALIDE`."""
        model_admin = OrganizationAdmin(Organization, admin.site)
        self.assertFalse(model_admin.has_change_permission(self.request(), self.organization))
        self.client.force_login(self.staff)
        self.client.post(reverse('admin:identity_organization_change', args=[self.organization.pk]), {
            'name': 'Renommée', 'is_verified': 'on', 'status': 'ACTIVE', 'verified': 'on',
        })
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Ma Boutique')
        from .services import get_verified_claims
        self.assertFalse(get_verified_claims([self.organization.pk]).get(self.organization.pk))

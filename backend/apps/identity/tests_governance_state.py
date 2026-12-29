"""État de gouvernance « administration à régulariser » et commande `sync_organization_governance` (L1-01-B10 ;
ADR 0010 D9, §4.5, §5.3, §6.5, §7, §8, §10 ; contrat d'API L1-01 §7.6 ; décision client Q17), plus les reprises de la
relecture de B9.

Couvre : chaque transition (départ, rétrogradation, retrait, désactivation, sanction bloquante posée, levée et échue,
réactivation, administration Django, nomination aboutie), cumul avec la suspension et l'archivage sans aucune
réactivation, aucune promotion automatique, organisation `MISSING` non publique (annuaire, offres, synchronisation),
idempotence et lots de la commande, `governance` servi à tous les rôles, notifications sans donnée personnelle, audit,
rattrapage de la migration 0024.
"""
import importlib
import io
import uuid
from apps.common.testing_clock import OrderedClockMixin
from apps.identity.testing import archive_as_member
from apps.identity.lifecycle import legacy_status
from apps.identity.testing import new_org
from datetime import timedelta
from unittest import mock

from django.apps import apps as django_apps
from django.contrib import admin
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.management import call_command
from django.db import NotSupportedError
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.catalog.models import Category
from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_PERMISSION, ContextDenied
from apps.common.factories import owner_kwargs
from apps.marketplace.models import Offer
from apps.moderation.models import AuditLog, Sanction
from apps.notifications.models import Notification
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import capabilities, governance, services
from .admin import OrganizationAdmin, OrganizationCreationReviewAdmin
from .models import HighAssuranceCategory, Membership, Organization, PrimaryAdminNomination, User

OWNER, ADMIN, EDITOR, ANALYST, MEMBER = (
    capabilities.ROLE_OWNER, capabilities.ROLE_ADMIN, capabilities.ROLE_EDITOR, capabilities.ROLE_ANALYST,
    capabilities.ROLE_MEMBER,
)
OK, MISSING = Organization.PRIMARY_ADMIN_OK, Organization.PRIMARY_ADMIN_MISSING
ORGS = '/api/v1/accounts/organizations/'
CONTEXTS = '/api/v1/accounts/contexts/'
STATE_ACTION = 'ORG_PRIMARY_ADMIN_STATE_CHANGED'
GOVERNANCE_EVENT = 'identity.organization_governance_changed'
SECRET_NAME = 'Zénobie Sentinelle-Orpheline'
SECRET_PHONE = '+243999000777'


def make_user(label, **extra):
    extra.setdefault('phone_verified', True)
    extra.setdefault('full_name', f'Nom {label}')
    return User.objects.create_user(email=f'{label}@example.com', password='x', **extra)


def login(user):
    client = APIClient()
    client.force_authenticate(User.objects.get(pk=user.pk))
    return client


class Base(OrderedClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Atelier Orphelin', org_type='ENTREPRISE')
        self.users, self.memberships = {}, {}
        for role in (OWNER, ADMIN, EDITOR, ANALYST, MEMBER):
            extra = {'full_name': SECRET_NAME, 'phone': SECRET_PHONE} if role == OWNER else {}
            user = make_user(role.lower(), **extra)
            self.users[role] = user
            self.memberships[role] = Membership.objects.create(organization=self.org, user=user, role=role)
        self.owner = self.users[OWNER]

    def add_owner(self, label='second', **extra):
        user = make_user(label, **extra)
        Membership.objects.create(organization=self.org, user=user, role=OWNER)
        return user

    def make_offer(self):
        return Offer.objects.create(
            **owner_kwargs(self.org, CONTEXT_ORGANIZATION, created_by=self.owner), category_id=uuid.uuid4(),
            commune_id=uuid.uuid4(), title='Une offre', description='d' * 40, price=10, seller_is_public=True,
        )

    def sanction(self, user, ends_at=None, apply=True):
        sanction = Sanction.objects.create(
            user=User.objects.get(pk=user.pk), sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='motif',
            ends_at=ends_at,
        )
        if apply:
            sanction.apply()
        return sanction

    def state(self, org=None):
        return Organization.objects.get(pk=(org or self.org).pk).primary_admin_state

    def since(self):
        return Organization.objects.get(pk=self.org.pk).primary_admin_missing_since

    def is_public(self):
        flag = services.is_seller_context_public(CONTEXT_ORGANIZATION, self.org.pk)
        response = APIClient().get(ORGS)
        listed = str(self.org.pk) in [row['id'] for row in response.json()['results']]
        self.assertEqual(flag, listed, "fiche publique et annuaire doivent concorder")
        return flag

    def offer_public(self, offer):
        return Offer.objects.get(pk=offer.pk).seller_is_public

    def state_audits(self):
        return list(AuditLog.objects.filter(action=STATE_ACTION).order_by('created_at').values_list('details', flat=True))

    def governance_changes(self):
        return [e.payload['change'] for e in OutboxEvent.objects.filter(event_type=GOVERNANCE_EVENT).order_by('created_at')]

    def roles(self):
        return dict(Membership.objects.filter(organization=self.org).values_list('user_id', 'role'))

    def run_sync(self):
        out = io.StringIO()
        call_command('sync_organization_governance', stdout=out)
        return out.getvalue()


class TransitionTests(Base):
    def test_a_new_organization_is_ok(self):
        organization = services.create_organization(make_user('createur'), 'Nouvelle', 'ONG')
        self.assertEqual(self.state(organization), OK)
        self.assertIsNone(Organization.objects.get(pk=organization.pk).primary_admin_missing_since)

    def test_departure_of_the_last_effective_primary_admin(self):
        self.add_owner(is_active=False)  # siège sans administrateur effectif
        self.assertTrue(self.is_public())
        services.leave_organization(self.owner, self.org.pk)
        self.assertEqual(self.state(), MISSING)
        self.assertIsNotNone(self.since())
        self.assertFalse(self.is_public())
        self.assertEqual(self.state_audits(), ['old=OK; new=MISSING; cause=membership'])
        self.assertEqual(self.governance_changes(), ['primary_admin_missing'])

    def test_self_demotion_of_the_last_effective_primary_admin(self):
        self.add_owner(is_active=False)
        services.change_member_role(self.owner, self.org.pk, self.owner.pk, ADMIN)
        self.assertEqual(self.state(), MISSING)
        self.assertEqual(self.state_audits(), ['old=OK; new=MISSING; cause=membership'])

    def test_refused_departure_changes_nothing(self):
        self.add_owner(is_active=False)
        self.make_offer()
        with self.assertRaises(services.OrganizationError) as caught:
            services.leave_organization(self.owner, self.org.pk)
        self.assertEqual(caught.exception.detail.code, 'last_effective_owner')
        self.assertEqual(self.state(), OK)
        self.assertEqual((self.state_audits(), self.governance_changes()), ([], []))

    def test_removal_or_departure_leaving_another_effective_primary_admin_changes_nothing(self):
        second = self.add_owner()
        services.revoke_member(self.owner, self.org.pk, second.pk)
        third = self.add_owner('troisieme')
        services.leave_organization(third, self.org.pk)
        self.assertEqual(self.state(), OK)
        self.assertEqual(self.state_audits(), [])

    def test_deactivation_and_reactivation_of_the_account(self):
        offer = self.make_offer()
        self.assertTrue(services.set_account_active(self.owner.pk, False))
        self.assertEqual(self.state(), MISSING)
        self.assertFalse(self.offer_public(offer))
        self.assertFalse(self.is_public())
        first_since = self.since()
        self.assertFalse(services.set_account_active(self.owner.pk, False))  # rejeu : aucun effet
        self.assertEqual(self.since(), first_since)
        self.assertTrue(services.set_account_active(self.owner.pk, True))
        self.assertEqual(self.state(), OK)
        self.assertIsNone(self.since())
        self.assertTrue(self.offer_public(offer))
        self.assertTrue(self.is_public())
        self.assertEqual(self.state_audits(), [
            'old=OK; new=MISSING; cause=account', 'old=MISSING; new=OK; cause=account',
        ])
        self.assertEqual(self.governance_changes(), ['primary_admin_missing', 'primary_admin_restored'])

    def test_deactivating_one_of_two_primary_admins_keeps_the_organization_ok(self):
        self.add_owner()
        services.set_account_active(self.owner.pk, False)
        self.assertEqual(self.state(), OK)
        self.assertEqual(self.state_audits(), [])

    def test_deactivating_another_role_changes_nothing(self):
        services.set_account_active(self.users[ADMIN].pk, False)
        self.assertEqual(self.state(), OK)

    def test_blocking_sanction_applied_then_lifted(self):
        offer = self.make_offer()
        sanction = self.sanction(self.owner)
        self.assertEqual(self.state(), MISSING)
        self.assertFalse(self.offer_public(offer))
        sanction.lift()
        self.assertEqual(self.state(), OK)
        self.assertTrue(self.offer_public(offer))
        self.assertEqual(self.governance_changes(), ['primary_admin_missing', 'primary_admin_restored'])

    def test_expired_sanction_lifted_by_the_scheduled_command(self):
        sanction = self.sanction(self.owner)
        Sanction.objects.filter(pk=sanction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        call_command('lift_expired_sanctions', stdout=io.StringIO())
        self.assertEqual(self.state(), OK)

    def test_django_admin_deactivation_and_reactivation(self):
        staff = make_user('super', is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        for active, expected in ((False, MISSING), (True, OK)):
            response = self.client.post(reverse('admin:identity_user_change', args=[self.owner.pk]), {
                'full_name': self.owner.full_name, 'email': self.owner.email, **({'is_active': 'on'} if active else {}),
                'rights_seen': services.rights_fingerprint(User.objects.get(pk=self.owner.pk))})
            self.assertEqual(response.status_code, 302, response.content[:300])
            self.assertEqual(self.state(), expected)

    def test_completed_nomination_restores_a_stale_state(self):
        # État périmé (rattrapage pas encore passé) : le siège ajouté par la nomination le recalcule aussitôt.
        Organization.objects.filter(pk=self.org.pk).update(
            primary_admin_state=MISSING, primary_admin_missing_since=timezone.now(),
        )
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, self.memberships[EDITOR].pk, 'PROMOTE', confirm=True, password='x',
        )
        self.assertEqual(self.state(), MISSING)  # créer une nomination ne change aucun siège
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        self.assertEqual(self.state(), OK)
        self.assertEqual(self.state_audits(), ['old=MISSING; new=OK; cause=membership'])

    def test_completed_transfer_never_goes_through_missing(self):
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, self.memberships[EDITOR].pk, 'TRANSFER', my_new_role=ADMIN, confirm=True,
            password='x',
        )
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        self.assertEqual(self.state(), OK)
        self.assertEqual((self.state_audits(), self.governance_changes()), ([], []))


class CumulationTests(Base):
    def setUp(self):
        super().setUp()
        self.staff = make_user('moderation', is_staff=True, is_superuser=True)

    def test_suspended_then_orphaned_then_restored_stays_suspended(self):
        services.impose_restriction(self.staff, self.org.pk, 'FULL_SUSPENSION', 'other')
        services.set_account_active(self.owner.pk, False)
        organization = Organization.objects.get(pk=self.org.pk)
        self.assertEqual((legacy_status(organization), organization.primary_admin_state), ('SUSPENDED', MISSING))
        services.set_account_active(self.owner.pk, True)
        organization.refresh_from_db()
        self.assertEqual((legacy_status(organization), organization.primary_admin_state), ('SUSPENDED', OK))
        self.assertFalse(self.is_public())

    def test_lifting_the_suspension_does_not_regularize_the_administration(self):
        services.set_account_active(self.owner.pk, False)
        services.impose_restriction(self.staff, self.org.pk, 'FULL_SUSPENSION', 'other')
        services.lift_all_suspensions(self.staff, self.org.pk, 'resolved')
        organization = Organization.objects.get(pk=self.org.pk)
        self.assertEqual((legacy_status(organization), organization.primary_admin_state), ('ACTIVE', MISSING))
        self.assertFalse(self.is_public())

    def test_last_primary_admin_leaving_an_archived_organization(self):
        archive_as_member(self.owner, self.org.pk)
        services.leave_organization(self.owner, self.org.pk)
        organization = Organization.objects.get(pk=self.org.pk)
        self.assertEqual((legacy_status(organization), organization.primary_admin_state), ('ARCHIVED', MISSING))


class NoAutomaticPromotionTests(Base):
    def test_nobody_is_promoted_on_entry_nor_by_the_command(self):
        before = self.roles()
        services.set_account_active(self.owner.pk, False)
        self.run_sync()
        self.assertEqual(self.roles(), before)
        self.assertFalse(PrimaryAdminNomination.objects.exists())

    def test_departure_promotes_nobody(self):
        self.add_owner(is_active=False)
        services.leave_organization(self.owner, self.org.pk)
        self.run_sync()
        self.assertEqual(
            Membership.objects.filter(organization=self.org, role=OWNER, status='ACTIVE', user__is_active=True).count(), 0,
        )
        for role in (ADMIN, EDITOR, ANALYST, MEMBER):
            self.assertEqual(Membership.objects.get(pk=self.memberships[role].pk).role, role)

    def test_no_member_can_nominate_in_a_missing_organization(self):
        services.set_account_active(self.owner.pk, False)
        for role in (ADMIN, EDITOR):
            with self.assertRaises(ContextDenied) as caught:
                services.create_primary_admin_nomination(
                    self.users[role], self.org.pk, self.memberships[MEMBER].pk, 'PROMOTE', confirm=True, password='x',
                )
            self.assertEqual(caught.exception.detail.code, DENY_PERMISSION)


class VisibilityTests(Base):
    def test_a_stored_missing_state_hides_the_organization_until_resynchronized(self):
        offer = self.make_offer()
        Organization.objects.filter(pk=self.org.pk).update(primary_admin_state=MISSING)
        self.assertFalse(self.is_public())
        call_command('sync_seller_visibility', stdout=io.StringIO())
        self.assertFalse(self.offer_public(offer))
        self.run_sync()  # un administrateur principal effectif existe : retour, offres comprises
        self.assertTrue(self.is_public())
        self.assertTrue(self.offer_public(offer))


class SyncCommandTests(Base):
    def test_restriction_without_deactivation_then_expiry(self):
        offer = self.make_offer()
        sanction = self.sanction(self.owner, apply=False)  # sanction posée sans passer par le service des comptes
        self.assertEqual(self.state(), OK)
        self.assertIn('1 état(s) corrigé(s)', self.run_sync())
        self.assertEqual(self.state(), MISSING)
        self.assertFalse(self.offer_public(offer))
        Sanction.objects.filter(pk=sanction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        self.run_sync()
        self.assertEqual(self.state(), OK)
        self.assertTrue(self.offer_public(offer))
        self.assertEqual(self.state_audits(), [
            'old=OK; new=MISSING; cause=sync', 'old=MISSING; new=OK; cause=sync',
        ])
        self.assertIsNone(AuditLog.objects.filter(action=STATE_ACTION).first().actor)

    def test_direct_database_write_is_caught_and_the_command_is_idempotent(self):
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.run_sync()
        since = self.since()
        audits, events = AuditLog.objects.count(), OutboxEvent.objects.count()
        self.assertIn('0 état(s) corrigé(s)', self.run_sync())
        self.assertEqual((AuditLog.objects.count(), OutboxEvent.objects.count()), (audits, events))
        self.assertEqual(self.since(), since)

    def test_every_batch_and_every_status_is_visited(self):
        orphans = [
            new_org(status=status, name=f'Orpheline {i}', org_type='ONG')
            for i, status in enumerate(('ACTIVE', 'SUSPENDED', 'ARCHIVED'))
        ]
        with mock.patch.object(governance, 'SYNC_BATCH_SIZE', 1):
            self.assertEqual(services.sync_organization_governance().states_changed, 3)
        self.assertEqual([self.state(o) for o in orphans], [MISSING] * 3)
        self.assertEqual([legacy_status(Organization.objects.get(pk=o.pk)) for o in orphans], ['ACTIVE', 'SUSPENDED', 'ARCHIVED'])
        self.assertEqual(self.state(), OK)

    def test_expired_nominations_are_expired(self):
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, self.memberships[EDITOR].pk, 'PROMOTE', confirm=True, password='x',
        )
        PrimaryAdminNomination.objects.filter(pk=nomination.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertIn('1 nomination(s) expirée(s)', self.run_sync())
        self.assertEqual(PrimaryAdminNomination.objects.get(pk=nomination.pk).status, 'EXPIRED')


class ApiAndNotificationTests(Base):
    def test_governance_is_served_to_every_role(self):
        services.set_account_active(self.owner.pk, False)
        expected = {'primary_admin_state': 'MISSING', 'under_review': False}
        for role in (ADMIN, EDITOR, ANALYST, MEMBER):
            client = login(self.users[role])
            internal = client.get(f'{ORGS}{self.org.pk}/internal/')
            self.assertEqual(internal.status_code, 200, role)
            self.assertEqual(internal.json()['governance'], expected, role)
            rows = client.get(CONTEXTS).json()['results']
            self.assertEqual([r['governance'] for r in rows if r['type'] == 'ORGANIZATION'], [expected], role)

    def test_outsider_reads_nothing(self):
        outsider = login(make_user('dehors'))
        self.assertEqual(outsider.get(f'{ORGS}{self.org.pk}/internal/').status_code, 403)

    def test_team_is_notified_on_entry_and_exit_without_personal_data(self):
        sanction = self.sanction(self.owner)
        dispatch_outbox_now()  # destinataires résolus à la livraison : le compte sanctionné est alors inactif
        sanction.lift()
        dispatch_outbox_now()
        team = {self.users[ADMIN].pk}  # seuls les gestionnaires d'équipe ; ni éditeur, ni analyste, ni membre
        expected = {
            "Administration à régulariser": (
                "« Atelier Orphelin » n'a plus d'administrateur principal actif. L'administration doit être "
                "régularisée.",
                team,
            ),
            "Administration régularisée": (
                "« Atelier Orphelin » a de nouveau un administrateur principal actif.", team | {self.owner.pk},
            ),
        }
        for title, (content, recipients) in expected.items():
            rows = Notification.objects.filter(title=title)
            self.assertEqual({row.user_id for row in rows}, recipients, title)
            self.assertEqual({row.content for row in rows}, {content})
        for role in (EDITOR, ANALYST, MEMBER):
            self.assertFalse(Notification.objects.filter(user=self.users[role], title__startswith='Administration').exists())
        traces = ' '.join(self.state_audits()) + ' '.join(
            str(e.payload) for e in OutboxEvent.objects.filter(event_type=GOVERNANCE_EVENT)
        )
        for secret in (SECRET_NAME, SECRET_PHONE, 'owner@example.com'):
            self.assertNotIn(secret, traces)


class MigrationBackfillTests(TestCase):
    migration = importlib.import_module('apps.identity.migrations.0024_primary_admin_state')

    def test_backfill_marks_only_organizations_without_an_active_primary_admin(self):
        led = Organization.objects.create(name='Dirigée', org_type='ONG')
        Membership.objects.create(organization=led, user=make_user('actif'), role=OWNER)
        inactive = new_org(status='SUSPENDED', name='Inactif', org_type='ONG')
        Membership.objects.create(organization=inactive, user=make_user('inactif', is_active=False), role=OWNER)
        revoked = new_org(status='ARCHIVED', name='Parti', org_type='ONG')
        Membership.objects.create(organization=revoked, user=make_user('parti'), role=OWNER, status='REVOKED')
        Membership.objects.create(organization=revoked, user=make_user('admin'), role=ADMIN)
        self.migration.mark_organizations_without_primary_admin(django_apps, None)
        rows = {o.pk: o for o in Organization.objects.all()}
        self.assertEqual((rows[led.pk].primary_admin_state, rows[led.pk].primary_admin_missing_since), (OK, None))
        for organization in (inactive, revoked):
            self.assertEqual(rows[organization.pk].primary_admin_state, MISSING)
            self.assertIsNotNone(rows[organization.pk].primary_admin_missing_since)
        self.assertEqual(legacy_status(rows[inactive.pk]), 'SUSPENDED')


# --- Reprises de la relecture de B9 ------------------------------------------------------------------------------

class B9ReviewFollowUpTests(Base):
    def test_creation_review_is_lifted_only_by_the_verification_group_even_for_a_superuser(self):
        Organization.objects.filter(pk=self.org.pk).update(creation_review_status='PENDING')
        superuser = make_user('racine', is_staff=True, is_superuser=True)
        request = RequestFactory().get('/')
        request.user = superuser
        admins = (
            OrganizationAdmin(Organization, admin.site),
            OrganizationCreationReviewAdmin(Organization, admin.site),
        )
        for model_admin in admins:
            self.assertFalse(model_admin.has_review_creation_permission(request))
        with self.assertRaises(ContextDenied) as caught:
            services.clear_organization_creation_review(superuser, self.org.pk)
        self.assertEqual(caught.exception.detail.code, DENY_PERMISSION)
        self.assertEqual(Organization.objects.get(pk=self.org.pk).creation_review_status, 'PENDING')

        call_command('setup_roles', verbosity=0)
        superuser.groups.add(Group.objects.get(name='Vérification'))
        request.user = User.objects.get(pk=superuser.pk)
        for model_admin in admins:
            self.assertTrue(model_admin.has_review_creation_permission(request))
        services.clear_organization_creation_review(request.user, self.org.pk)
        self.assertEqual(Organization.objects.get(pk=self.org.pk).creation_review_status, 'CLEARED')

    def test_declined_notification_is_neutral_after_a_withdrawn_acceptance(self):
        Organization.objects.filter(pk=self.org.pk).update(assurance_level='ENHANCED')
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, self.memberships[EDITOR].pk, 'PROMOTE', confirm=True, password='x',
        )
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        services.decline_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk)
        dispatch_outbox_now()
        contents = set(Notification.objects.filter(user=self.owner).values_list('content', flat=True))
        self.assertIn(
            "La personne proposée n'a pas donné suite à la nomination d'administrateur principal de "
            "« Atelier Orphelin ».", contents,
        )
        self.assertFalse([c for c in contents if 'refusée par la personne' in c])

    def test_upsert_of_high_assurance_categories_is_refused(self):
        category = Category.objects.create(name='Banque', slug='banque-b10')
        HighAssuranceCategory.objects.create(category_id=category.pk, level='PRE_VERIFICATION')
        row = HighAssuranceCategory(category_id=category.pk, level='ENHANCED')
        with self.assertRaises(NotSupportedError):
            HighAssuranceCategory.objects.bulk_create(
                [row], update_conflicts=True, update_fields=['level'], unique_fields=['category_id'],
            )
        with self.assertRaises(NotSupportedError):
            HighAssuranceCategory.objects.all().bulk_create([row], None, False, True, ['level'], ['category_id'])
        self.assertEqual(HighAssuranceCategory.objects.get().level, 'PRE_VERIFICATION')
        HighAssuranceCategory.objects.bulk_create([row], ignore_conflicts=True)  # insertion seule : permise
        self.assertEqual(HighAssuranceCategory.objects.get().level, 'PRE_VERIFICATION')

    def test_transfer_is_rolled_back_when_the_second_role_change_fails(self):
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, self.memberships[EDITOR].pk, 'TRANSFER', my_new_role=ADMIN, confirm=True,
            password='x',
        )
        audits, events = AuditLog.objects.count(), OutboxEvent.objects.count()
        real = governance._apply_role_change
        seen = []

        def fail_on_second(actor, organization, membership, new_role, **kwargs):
            if seen:
                # La promotion de la cible a réellement été écrite avant l'échec.
                self.assertEqual(Membership.objects.get(pk=self.memberships[EDITOR].pk).role, OWNER)
                raise RuntimeError('échec simulé')
            seen.append(membership.pk)
            return real(actor, organization, membership, new_role, **kwargs)

        with mock.patch.object(governance, '_apply_role_change', side_effect=fail_on_second):
            with self.assertRaisesMessage(RuntimeError, 'échec simulé'):
                services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        self.assertEqual(seen, [self.memberships[EDITOR].pk])
        self.assertEqual(self.roles()[self.users[EDITOR].pk], EDITOR)
        self.assertEqual(self.roles()[self.owner.pk], OWNER)
        self.assertEqual(PrimaryAdminNomination.objects.get(pk=nomination.pk).status, 'PENDING_ACCEPTANCE')
        self.assertEqual((AuditLog.objects.count(), OutboxEvent.objects.count()), (audits, events))


class AccountDeletionTests(Base):
    def test_deleting_the_last_primary_admin_of_an_archived_organization_is_caught_by_the_hourly_command(self):
        archive_as_member(self.owner, self.org.pk)
        User.objects.get(pk=self.owner.pk).delete()
        self.assertEqual(self.state(), OK)  # fenêtre acceptée (ADR 0010 §11)
        self.assertEqual(services.sync_organization_governance().states_changed, 1)
        self.assertEqual(self.state(), MISSING)
        self.assertEqual(legacy_status(Organization.objects.get(pk=self.org.pk)), 'ARCHIVED')
        self.assertEqual(self.state_audits(), ['old=OK; new=MISSING; cause=sync'])

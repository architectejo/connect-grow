"""Nomination d'un administrateur principal, niveau d'assurance, groupe Vérification (L1-01-B9 ; ADR 0010 D5, D6, D7,
§4.4 à §4.7, §5.2, §6.3, §8, §9, §11, §12 ; contrat d'API L1-01 §7.2 et §7.3).

Couvre : machine d'états (création, acceptation, refus, annulation, revue, expiration, invalidation), aucun droit avant
l'acceptation et la revue, ressaisie du mot de passe, IDOR et réponses uniformes, concurrence logique (revérification
sous verrou), conflit d'intérêts du réviseur, `last_owner`, D7 (rétrogradation d'un autre administrateur principal),
refus de `PATCH role=OWNER`, retrait de `transfer-ownership/`, niveau d'assurance (jamais abaissé automatiquement, jamais
public), notifications neutres, audit sans donnée personnelle, `setup_roles`, admin (file de revue, réglages réservés),
journalisation du plafond technique (confirmation d'invitation, `add_member`), règle 2 (aucun plan).
"""
import inspect
import json
from datetime import timedelta
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from apps.catalog.models import Category
from apps.common.contexts import DENY_OBJECT_STATE, DENY_PERMISSION, DENY_RELATION, DENY_SECURITY, ContextDenied
from apps.moderation.models import AuditLog, Sanction
from apps.notifications.models import Notification
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import capabilities, governance, services
from .admin import IdentitySettingsAdmin, OrganizationCreationReviewAdmin, PrimaryAdminNominationAdmin
from .models import (
    HighAssuranceCategory, IdentitySettings, Membership, Organization, OrganizationCategory,
    OrganizationCreationReview, OrganizationInvitation, PrimaryAdminNomination, User,
)

OWNER, ADMIN, EDITOR, ANALYST, MEMBER = (
    capabilities.ROLE_OWNER, capabilities.ROLE_ADMIN, capabilities.ROLE_EDITOR, capabilities.ROLE_ANALYST,
    capabilities.ROLE_MEMBER,
)
N = PrimaryAdminNomination
ORGS = '/api/v1/accounts/organizations/'
STAFF = '/api/v1/accounts/staff/primary-admin-nominations/'
PASSWORD = 'x'
SECRET_NAME = 'Zénobie Sentinelle-Gouvernance'
SECRET_PHONE = '+243999000555'
LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'b9-throttle'}}
NOMINATION_KEYS = {
    'nomination_id', 'kind', 'status', 'target', 'initiated_by_display_name', 'initiator_new_role',
    'requires_review', 'created_at', 'expires_at', 'decided_at', 'is_target_me', 'is_mine', 'can_cancel',
}


def make_user(label, **extra):
    extra.setdefault('phone_verified', True)
    extra.setdefault('full_name', f'Nom {label}')
    return User.objects.create_user(email=f'{label}@example.com', password=PASSWORD, **extra)


def login(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def staff_with(*codenames, label='staff'):
    user = make_user(label, is_staff=True)
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return User.objects.get(pk=user.pk)


def url_nominations(org):
    return f'{ORGS}{org.pk}/primary-admin-nominations/'


def url_action(org, nomination, action):
    return f'{ORGS}{org.pk}/primary-admin-nominations/{nomination.pk}/{action}/'


def url_member(org, membership):
    return f'{ORGS}{org.pk}/members/{membership.pk}/'


@override_settings(CACHES=LOCMEM_CACHE)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Atelier Gouvernance', org_type='ENTREPRISE')
        self.users, self.memberships = {}, {}
        for role in (OWNER, ADMIN, EDITOR, ANALYST, MEMBER):
            user = make_user(role.lower())
            self.users[role] = user
            self.memberships[role] = Membership.objects.create(organization=self.org, user=user, role=role)
        self.owner = self.users[OWNER]
        self.outsider = make_user('dehors')

    def fresh(self, user):
        return User.objects.get(pk=user.pk)

    def role_of(self, role_or_membership):
        membership = (
            self.memberships[role_or_membership] if isinstance(role_or_membership, str) else role_or_membership
        )
        return Membership.objects.get(pk=membership.pk).role

    def nominate(self, target_role=EDITOR, kind='PROMOTE', actor=None, my_new_role=None, org=None):
        return services.create_primary_admin_nomination(
            actor or self.owner, (org or self.org).pk, self.memberships[target_role].pk, kind,
            my_new_role=my_new_role, confirm=True, password=PASSWORD,
        )

    def status_of(self, nomination):
        return N.objects.get(pk=nomination.pk).status

    def enhance(self, org=None, level=Organization.ASSURANCE_ENHANCED):
        Organization.objects.filter(pk=(org or self.org).pk).update(assurance_level=level)

    def add_owner(self, label='second-owner'):
        user = make_user(label)
        membership = Membership.objects.create(organization=self.org, user=user, role=OWNER)
        return user, membership

    def assertCode(self, exc, code):
        detail = getattr(exc, 'detail', None)
        self.assertEqual(getattr(detail, 'code', None) or getattr(exc, 'code', None), code, detail)

    def assertRaisesCode(self, expected, func, *args, **kwargs):
        with self.assertRaises((services.OrganizationError, ContextDenied)) as ctx:
            func(*args, **kwargs)
        self.assertCode(ctx.exception, expected)
        return ctx.exception


# --- Création --------------------------------------------------------------------------------------------------

class CreationTests(Base):
    def post(self, actor=None, **body):
        payload = {'membership_id': str(self.memberships[EDITOR].pk), 'kind': 'PROMOTE', 'confirm': True,
                   'password': PASSWORD, **body}
        return login(actor or self.owner).post(url_nominations(self.org), payload, format='json')

    def test_nominal_promote_changes_no_role_and_is_audited_and_published(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(set(body), NOMINATION_KEYS)
        self.assertEqual(set(body['target']), {'membership_id', 'display_name'})
        self.assertEqual(body['status'], N.STATUS_PENDING_ACCEPTANCE)
        self.assertEqual(body['target']['membership_id'], str(self.memberships[EDITOR].pk))
        self.assertIsNone(body['initiator_new_role'])
        self.assertEqual((body['is_mine'], body['is_target_me'], body['can_cancel']), (True, False, True))
        self.assertFalse(body['requires_review'])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        # Aucun rôle ne change avant l'acceptation.
        self.assertEqual(self.role_of(EDITOR), EDITOR)
        nomination = N.objects.get()
        entry = AuditLog.objects.get(action='ORG_PRIMARY_ADMIN_NOMINATION_REQUESTED')
        self.assertEqual(entry.actor, self.owner)
        self.assertEqual(entry.target_id, nomination.pk)
        self.assertEqual(entry.context_id, self.org.pk)
        self.assertIn('reauth=true', entry.details)
        self.assertIn(f'target_user={self.users[EDITOR].pk}', entry.details)
        event = OutboxEvent.objects.get(event_type='identity.primary_admin_nomination_changed')
        self.assertEqual(set(event.payload), {
            'organization_id', 'nomination_id', 'kind', 'change', 'target_user_id', 'initiator_id', 'actor_id',
            'requires_review',
        })
        self.assertEqual(event.payload['change'], 'requested')
        expected = timezone.now() + timedelta(days=IdentitySettings.get_solo().primary_admin_nomination_ttl_days)
        self.assertLess(abs((nomination.expires_at - expected).total_seconds()), 60)

    def test_transfer_requires_a_fallback_role_never_owner(self):
        self.assertEqual(self.post(kind='TRANSFER').status_code, 400)
        response = self.post(kind='TRANSFER', my_new_role=OWNER)
        self.assertEqual(response.status_code, 400)
        self.assertIn('my_new_role', response.json())
        for role in (ADMIN, EDITOR, ANALYST, MEMBER):  # Membre gardé en dernier choix (Q-D2-3)
            self.assertIn(role, governance.TRANSFER_SELF_ROLES)
        response = self.post(kind='TRANSFER', my_new_role=MEMBER)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['initiator_new_role'], MEMBER)

    def test_unknown_kind_is_a_field_error(self):
        response = self.post(kind='OWNERSHIP')
        self.assertEqual(response.status_code, 400)
        self.assertIn('kind', response.json())

    def test_confirmation_and_password_are_required_and_a_wrong_password_creates_nothing(self):
        self.assertEqual(self.post(confirm=False).json()['code'], 'confirmation_required')
        self.assertEqual(self.post(password='').json()['code'], 'password_required')
        response = self.post(password='faux')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'reauthentication_failed'))
        self.assertFalse(N.objects.exists())
        entry = AuditLog.objects.get(action='ORG_SENSITIVE_REAUTH_FAILED')
        self.assertIn('action=nominate_primary_admin', entry.details)
        self.assertNotIn('faux', entry.details)

    def test_only_an_effective_primary_admin_may_nominate(self):
        for role in (ADMIN, EDITOR, ANALYST, MEMBER):
            with self.subTest(role=role):
                response = self.post(actor=self.users[role], membership_id=str(self.memberships[ANALYST].pk))
                self.assertEqual((response.status_code, response.json()['code']), (403, DENY_PERMISSION))
        self.assertEqual(self.post(actor=self.outsider).json()['code'], DENY_RELATION)
        Sanction.objects.create(user=self.owner, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        self.assertEqual(self.post().json()['code'], DENY_SECURITY)
        self.assertFalse(N.objects.exists())

    def test_suspended_and_archived_organizations_are_refused(self):
        Organization.objects.filter(pk=self.org.pk).update(status=Organization.STATUS_SUSPENDED)
        self.assertEqual(self.post().json()['code'], DENY_SECURITY)
        Organization.objects.filter(pk=self.org.pk).update(status=Organization.STATUS_ARCHIVED)
        self.assertEqual(self.post().json()['code'], DENY_OBJECT_STATE)  # transfert depuis une archivée retiré

    def test_invalid_targets(self):
        response = self.post(membership_id=str(self.memberships[OWNER].pk))
        self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_nomination'))
        _, co_owner = self.add_owner()
        self.assertEqual(self.post(membership_id=str(co_owner.pk)).json()['code'], 'invalid_nomination')
        other = Organization.objects.create(name='Autre', org_type='ONG')
        foreign = Membership.objects.create(organization=other, user=make_user('etranger'), role=EDITOR)
        for membership_id in (str(foreign.pk), '00000000-0000-0000-0000-000000000000', 'pas-un-uuid'):
            with self.subTest(membership_id=membership_id):
                response = self.post(membership_id=membership_id)
                self.assertEqual((response.status_code, response.json()['code']), (404, 'member_not_found'))
        Sanction.objects.create(user=self.users[EDITOR], sanction_type='BANNISSEMENT', reason='x')
        self.assertEqual(self.post().json()['code'], 'user_unavailable')
        self.assertFalse(N.objects.exists())

    def test_one_open_nomination_per_target_and_one_transfer_per_organization(self):
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post().json()['code'], 'nomination_already_open')
        _, second_owner_membership = self.add_owner()
        second_owner = second_owner_membership.user
        self.assertEqual(
            self.post(membership_id=str(self.memberships[ANALYST].pk), kind='TRANSFER', my_new_role=ADMIN).status_code,
            201,
        )
        response = self.post(
            actor=second_owner, membership_id=str(self.memberships[ADMIN].pk), kind='TRANSFER', my_new_role=ADMIN,
        )
        self.assertEqual(response.json()['code'], 'nomination_already_open')  # deux TRANSFER croisés : refusé
        self.assertEqual(self.post(actor=second_owner, membership_id=str(self.memberships[ADMIN].pk)).status_code, 201)

    def test_an_expired_nomination_does_not_block_a_new_one(self):
        nomination = self.nominate()
        N.objects.filter(pk=nomination.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.post().status_code, 201)

    def test_concurrent_creation_is_refused_under_the_lock(self):
        """Deux nominations simultanées pour la même cible (ADR 0010 §11) : la seconde, qui a passé les contrôles
        avant verrou, est refusée sous le verrou."""
        _, co_owner = self.add_owner()
        original = governance._require_reauthentication
        raced = []

        def concurrent(*args, **kwargs):
            original(*args, **kwargs)
            if not raced:
                raced.append(1)
                self.nominate(actor=co_owner.user)  # l'autre administrateur principal gagne la course

        with mock.patch.object(governance, '_require_reauthentication', side_effect=concurrent):
            self.assertRaisesCode('nomination_already_open', self.nominate)
        self.assertEqual(N.objects.count(), 1)

    def test_target_promoted_between_check_and_lock_is_refused(self):
        original = governance._require_reauthentication

        def concurrent(*args, **kwargs):
            original(*args, **kwargs)
            Membership.objects.filter(pk=self.memberships[EDITOR].pk).update(role=OWNER)

        with mock.patch.object(governance, '_require_reauthentication', side_effect=concurrent):
            self.assertRaisesCode('invalid_nomination', self.nominate)
        self.assertFalse(N.objects.exists())

    def test_org_quota_is_counted_after_authorization(self):
        rates = {**SimpleRateThrottle.THROTTLE_RATES, 'nomination_create_org': '1/day'}
        with mock.patch.object(SimpleRateThrottle, 'THROTTLE_RATES', rates):
            self.assertEqual(self.post(actor=self.outsider).status_code, 403)  # ne consomme pas le quota
            self.assertEqual(self.post(actor=self.users[ADMIN]).status_code, 403)
            self.assertEqual(self.post().status_code, 201)
            self.assertEqual(self.post(membership_id=str(self.memberships[ANALYST].pk)).status_code, 429)

    def test_fallback_rates_exist_without_settings(self):
        from .throttles import NominationCreateOrgThrottle, StaffReviewThrottle
        with mock.patch.object(SimpleRateThrottle, 'THROTTLE_RATES', {}):
            self.assertEqual(NominationCreateOrgThrottle().rate, '5/day')
            self.assertEqual(StaffReviewThrottle().rate, '300/hour')

    def test_requires_review_snapshot_in_enhanced_organization_or_sensitive_category(self):
        self.enhance()
        self.assertTrue(self.nominate().requires_review)
        other = Organization.objects.create(name='Banque', org_type='ENTREPRISE')
        owner = make_user('banquier')
        Membership.objects.create(organization=other, user=owner, role=OWNER)
        editor = Membership.objects.create(organization=other, user=make_user('guichet'), role=EDITOR)
        category = Category.objects.create(name='Banques')
        OrganizationCategory.objects.create(organization=other, category_id=category.pk)
        HighAssuranceCategory.objects.create(category_id=category.pk, level=Organization.ASSURANCE_PRE_VERIFICATION)
        nomination = services.create_primary_admin_nomination(
            owner, other.pk, editor.pk, 'PROMOTE', confirm=True, password=PASSWORD,
        )
        self.assertTrue(nomination.requires_review)


# --- Acceptation, refus ------------------------------------------------------------------------------------------

class AcceptanceTests(Base):
    def accept(self, nomination, user=None, confirm=True):
        return login(user or self.users[EDITOR]).post(
            url_action(self.org, nomination, 'accept'), {'confirm': confirm}, format='json',
        )

    def test_no_owner_right_before_acceptance(self):
        self.nominate()
        self.assertRaisesCode(DENY_PERMISSION, services.archive_organization, self.users[EDITOR], self.org.pk)
        self.assertNotIn('org.archive', login(self.users[EDITOR]).get(f'{ORGS}{self.org.pk}/internal/').json()['capabilities'])

    def test_promote_accepted_in_a_standard_organization_completes_at_once(self):
        nomination = self.nominate()
        before = OutboxEvent.objects.filter(payload__reason='owners_changed').count()
        response = self.accept(nomination)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body['status'], N.STATUS_COMPLETED)
        self.assertTrue(body['is_target_me'])
        self.assertIsNotNone(body['decided_at'])
        self.assertEqual(self.role_of(EDITOR), OWNER)
        self.assertEqual(self.role_of(OWNER), OWNER)  # PROMOTE : l'initiateur le reste
        self.assertEqual(OutboxEvent.objects.filter(payload__reason='owners_changed').count(), before + 1)
        services.archive_organization(self.fresh(self.users[EDITOR]), self.org.pk)  # droits dès la requête suivante
        for action in ('ORG_PRIMARY_ADMIN_NOMINATION_ACCEPTED', 'ORG_PRIMARY_ADMIN_NOMINATION_COMPLETED'):
            self.assertTrue(AuditLog.objects.filter(action=action, actor=self.users[EDITOR]).exists(), action)
        change = AuditLog.objects.get(action='MEMBERSHIP_ROLE_CHANGED')
        self.assertIn('via=nomination', change.details)
        membership_event = OutboxEvent.objects.get(event_type='identity.membership_changed')
        self.assertEqual(membership_event.payload['via'], 'nomination')
        self.assertFalse(AuditLog.objects.filter(action='ORG_OWNERSHIP_TRANSFERRED').exists())

    def test_transfer_accepted_moves_the_initiator_to_the_chosen_role(self):
        nomination = self.nominate(target_role=ADMIN, kind='TRANSFER', my_new_role=ANALYST)
        self.assertEqual(self.accept(nomination, user=self.users[ADMIN]).json()['status'], N.STATUS_COMPLETED)
        self.assertEqual(self.role_of(ADMIN), OWNER)
        self.assertEqual(self.role_of(OWNER), ANALYST)
        entry = AuditLog.objects.get(action='ORG_OWNERSHIP_TRANSFERRED')
        self.assertIn(f'from_user={self.owner.pk}; to_user={self.users[ADMIN].pk}', entry.details)
        self.assertEqual(AuditLog.objects.filter(action='MEMBERSHIP_ROLE_CHANGED').count(), 2)
        self.assertEqual(services.count_active_owners(self.org.pk), 1)

    def test_transfer_voids_the_other_nominations_of_the_initiator(self):
        promote = self.nominate(target_role=ANALYST)
        transfer = self.nominate(target_role=ADMIN, kind='TRANSFER', my_new_role=ADMIN)
        self.accept(transfer, user=self.users[ADMIN])
        promote = N.objects.get(pk=promote.pk)
        self.assertEqual((promote.status, promote.void_reason), (N.STATUS_VOID, 'initiator_lost_authority'))

    def test_confirmation_is_required(self):
        nomination = self.nominate()
        response = self.accept(nomination, confirm=False)
        self.assertEqual((response.status_code, response.json()['code']), (400, 'confirmation_required'))
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)

    def test_only_the_target_may_accept_or_decline_idor_gives_404(self):
        nomination = self.nominate()
        for role in (OWNER, ADMIN, ANALYST, MEMBER):
            with self.subTest(role=role):
                response = self.accept(nomination, user=self.users[role])
                self.assertEqual((response.status_code, response.json()['code']), (404, 'nomination_not_found'))
                response = login(self.users[role]).post(url_action(self.org, nomination, 'decline'))
                self.assertEqual(response.json()['code'], 'nomination_not_found')
        other = Organization.objects.create(name='Autre', org_type='ONG')
        Membership.objects.create(organization=other, user=self.users[EDITOR], role=EDITOR)
        response = login(self.users[EDITOR]).post(
            url_action(other, nomination, 'accept'), {'confirm': True}, format='json',
        )
        self.assertEqual(response.json()['code'], 'nomination_not_found')  # autre organisation dans le chemin
        self.assertEqual(self.accept(nomination, user=self.outsider).json()['code'], DENY_RELATION)
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)

    def test_accepting_twice_or_after_expiry_is_refused(self):
        nomination = self.nominate()
        self.assertEqual(self.accept(nomination).status_code, 200)
        self.assertEqual(self.accept(nomination).json()['code'], 'nomination_not_pending')
        late = self.nominate(target_role=ANALYST)
        N.objects.filter(pk=late.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.accept(late, user=self.users[ANALYST]).json()['code'], 'nomination_not_pending')
        self.assertEqual(self.role_of(ANALYST), ANALYST)
        listing = login(self.owner).get(url_nominations(self.org), {'status': 'closed'}).json()['results']
        self.assertEqual({row['nomination_id']: row['status'] for row in listing}[str(late.pk)], N.STATUS_EXPIRED)

    def test_enhanced_organization_goes_to_review_without_any_role_change(self):
        self.enhance()
        nomination = self.nominate()
        body = self.accept(nomination).json()
        self.assertEqual(body['status'], N.STATUS_PENDING_REVIEW)
        self.assertTrue(body['requires_review'])
        self.assertEqual(self.role_of(EDITOR), EDITOR)
        self.assertRaisesCode(DENY_PERMISSION, services.archive_organization, self.users[EDITOR], self.org.pk)
        stored = N.objects.get(pk=nomination.pk)
        self.assertIsNotNone(stored.accepted_at)
        expected = timezone.now() + timedelta(days=IdentitySettings.get_solo().primary_admin_review_ttl_days)
        self.assertLess(abs((stored.expires_at - expected).total_seconds()), 60)
        self.assertEqual(
            OutboxEvent.objects.filter(event_type='identity.primary_admin_nomination_changed').latest('created_at')
            .payload['change'], 'review_requested',
        )
        self.assertEqual(self.accept(nomination).json()['code'], 'nomination_not_pending')

    def test_level_raised_after_creation_still_sends_to_review(self):
        nomination = self.nominate()
        self.assertFalse(nomination.requires_review)
        reviewer = staff_with('set_assurance_level', label='assurance')
        services.set_organization_assurance_level(reviewer, self.org.pk, 'ENHANCED', 'regulated_sector')
        self.assertTrue(N.objects.get(pk=nomination.pk).requires_review)
        self.assertEqual(self.accept(nomination).json()['status'], N.STATUS_PENDING_REVIEW)

    def test_decline(self):
        nomination = self.nominate()
        response = login(self.users[EDITOR]).post(url_action(self.org, nomination, 'decline'))
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.status_of(nomination), N.STATUS_DECLINED)
        self.assertTrue(AuditLog.objects.filter(action='ORG_PRIMARY_ADMIN_NOMINATION_DECLINED').exists())
        again = login(self.users[EDITOR]).post(url_action(self.org, nomination, 'decline'))
        self.assertEqual(again.json()['code'], 'nomination_not_pending')
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_a_restricted_target_cannot_accept_and_the_nomination_stays_open(self):
        nomination = self.nominate()
        sanction = Sanction.objects.create(user=self.users[EDITOR], sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        self.assertEqual(self.accept(nomination).json()['code'], DENY_SECURITY)
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)
        sanction.delete()
        self.assertEqual(self.accept(nomination).json()['status'], N.STATUS_COMPLETED)

    def test_suspended_organization_refuses_acceptance(self):
        nomination = self.nominate()
        Organization.objects.filter(pk=self.org.pk).update(status=Organization.STATUS_SUSPENDED)
        self.assertEqual(self.accept(nomination).json()['code'], DENY_SECURITY)
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)


# --- Invalidation (revalidation sous verrou) ---------------------------------------------------------------------

class InvalidationTests(Base):
    def assertVoid(self, nomination, reason):
        stored = N.objects.get(pk=nomination.pk)
        self.assertEqual((stored.status, stored.void_reason), (N.STATUS_VOID, reason))
        self.assertTrue(AuditLog.objects.filter(
            action='ORG_PRIMARY_ADMIN_NOMINATION_VOIDED', target_id=nomination.pk, details__contains=reason,
        ).exists())

    def test_target_leaving_or_removed_voids_in_the_same_transaction(self):
        left = self.nominate()
        services.leave_organization(self.users[EDITOR], self.org.pk)
        self.assertVoid(left, 'target_left')
        removed = self.nominate(target_role=ANALYST)
        services.remove_member(self.owner, self.org.pk, self.memberships[ANALYST].pk)
        self.assertVoid(removed, 'target_left')

    def test_target_role_change_voids(self):
        nomination = self.nominate()
        services.change_role(self.users[ADMIN], self.org.pk, self.memberships[EDITOR].pk, ANALYST)
        self.assertVoid(nomination, 'target_role_changed')

    def test_initiator_losing_the_seat_voids(self):
        _, co_owner = self.add_owner()
        nomination = self.nominate()
        services.change_role(self.owner, self.org.pk, self.memberships[OWNER].pk, ADMIN, confirm=True, password=PASSWORD)
        self.assertVoid(nomination, 'initiator_lost_authority')
        response = login(self.users[EDITOR]).post(url_action(self.org, nomination, 'accept'), {'confirm': True},
                                                  format='json')
        self.assertEqual(response.json()['code'], 'nomination_not_pending')
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_initiator_sanctioned_after_creation_is_caught_at_acceptance(self):
        nomination = self.nominate()
        Sanction.objects.create(user=self.owner, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        response = login(self.users[EDITOR]).post(url_action(self.org, nomination, 'accept'), {'confirm': True},
                                                  format='json')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'nomination_not_pending'))
        self.assertVoid(nomination, 'initiator_lost_authority')  # l'invalidation survit au refus
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_target_leaving_between_lookup_and_lock_is_voided(self):
        nomination = self.nominate()
        Membership.objects.filter(pk=self.memberships[EDITOR].pk).update(status=Membership.STATUS_REVOKED)
        # Écriture directe (sans le service) : l'acceptation, qui relit sous verrou, rattrape l'écart.
        Membership.objects.filter(pk=self.memberships[EDITOR].pk).update(status=Membership.STATUS_ACTIVE)
        Membership.objects.filter(pk=self.memberships[EDITOR].pk).update(role=OWNER)
        self.assertRaisesCode(
            'nomination_not_pending', services.accept_primary_admin_nomination,
            self.users[EDITOR], self.org.pk, nomination.pk, confirm=True,
        )
        self.assertVoid(nomination, 'superseded')

    def test_void_all_for_user(self):
        as_target = self.nominate()
        as_initiator = self.nominate(target_role=ANALYST)
        self.assertEqual(services.void_all_for_user(None, self.users[EDITOR].pk, 'target_unavailable'), 1)
        self.assertVoid(as_target, 'target_unavailable')
        self.assertEqual(services.void_all_for_user(None, self.owner.pk, 'initiator_lost_authority'), 1)
        self.assertVoid(as_initiator, 'initiator_lost_authority')


# --- Annulation ----------------------------------------------------------------------------------------------------

class CancelTests(Base):
    def cancel(self, nomination, user):
        return login(user).post(url_action(self.org, nomination, 'cancel'))

    def test_initiator_and_any_primary_admin_may_cancel(self):
        nomination = self.nominate()
        self.assertEqual(self.cancel(nomination, self.owner).status_code, 204)
        self.assertEqual(self.status_of(nomination), N.STATUS_CANCELLED)
        self.assertEqual(self.cancel(nomination, self.owner).json()['code'], 'nomination_not_pending')
        co_owner, _ = self.add_owner()
        other = self.nominate(target_role=ANALYST)
        self.assertEqual(self.cancel(other, co_owner).status_code, 204)

    def test_admin_sees_but_cannot_cancel_and_others_get_404(self):
        nomination = self.nominate()
        response = self.cancel(nomination, self.users[ADMIN])
        self.assertEqual((response.status_code, response.json()['code']), (403, DENY_PERMISSION))
        response = self.cancel(nomination, self.users[ANALYST])
        self.assertEqual((response.status_code, response.json()['code']), (404, 'nomination_not_found'))
        response = self.cancel(nomination, self.users[EDITOR])  # la cible refuse, elle n'annule pas
        self.assertEqual(response.json()['code'], DENY_PERMISSION)
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)

    def test_a_nomination_under_review_can_be_cancelled(self):
        self.enhance()
        nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        self.assertEqual(self.cancel(nomination, self.owner).status_code, 204)
        self.assertEqual(self.status_of(nomination), N.STATUS_CANCELLED)


# --- Liste -----------------------------------------------------------------------------------------------------

class ListTests(Base):
    def test_managers_see_all_others_only_theirs(self):
        mine = self.nominate()
        other = self.nominate(target_role=ANALYST)
        for role in (OWNER, ADMIN):
            rows = login(self.users[role]).get(url_nominations(self.org)).json()['results']
            self.assertEqual({r['nomination_id'] for r in rows}, {str(mine.pk), str(other.pk)}, role)
        rows = login(self.users[EDITOR]).get(url_nominations(self.org)).json()
        self.assertEqual(set(rows), {'count', 'next', 'previous', 'results'})
        self.assertEqual([r['nomination_id'] for r in rows['results']], [str(mine.pk)])
        self.assertTrue(rows['results'][0]['is_target_me'])
        self.assertFalse(rows['results'][0]['can_cancel'])
        self.assertEqual(login(self.users[MEMBER]).get(url_nominations(self.org)).json()['count'], 0)
        admin_rows = login(self.users[ADMIN]).get(url_nominations(self.org)).json()['results']
        self.assertFalse(any(r['can_cancel'] or r['is_mine'] for r in admin_rows))

    def test_status_filter_and_errors(self):
        nomination = self.nominate()
        services.cancel_primary_admin_nomination(self.owner, self.org.pk, nomination.pk)
        client = login(self.owner)
        self.assertEqual(client.get(url_nominations(self.org)).json()['count'], 0)
        closed = client.get(url_nominations(self.org), {'status': 'closed'}).json()['results']
        self.assertEqual(closed[0]['status'], N.STATUS_CANCELLED)
        self.assertFalse(closed[0]['can_cancel'])
        self.assertEqual(client.get(url_nominations(self.org), {'status': 'OPEN'}).status_code, 400)
        self.assertEqual(login(self.outsider).get(url_nominations(self.org)).json()['code'], DENY_RELATION)

    def test_no_personal_data_and_query_count_independent_of_page(self):
        target = self.users[EDITOR]
        User.objects.filter(pk=target.pk).update(full_name=SECRET_NAME, phone=SECRET_PHONE)
        self.nominate()
        content = login(self.owner).get(url_nominations(self.org)).content.decode()
        self.assertIn('Zénobie S.', content)
        for secret in (SECRET_NAME, SECRET_PHONE, target.email, str(target.pk), 'assurance'):
            self.assertNotIn(secret, content)
        client = login(self.owner)
        client.get(url_nominations(self.org))
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as one:
            client.get(url_nominations(self.org))
        self.nominate(target_role=ANALYST)
        self.nominate(target_role=MEMBER)
        with CaptureQueriesContext(connection) as three:
            client.get(url_nominations(self.org))
        self.assertEqual(len(one), len(three))


# --- Revue par l'équipe Vérification ------------------------------------------------------------------------------

class ReviewTests(Base):
    def setUp(self):
        super().setUp()
        self.enhance()
        self.nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, self.nomination.pk, confirm=True)
        self.reviewer = staff_with('review_primaryadminnomination', label='verif')

    def decide(self, decision='APPROVE', reason='authority_confirmed', staff=None, nomination=None):
        return login(staff or self.reviewer).post(
            f'{STAFF}{(nomination or self.nomination).pk}/decision/',
            {'decision': decision, 'reason_code': reason}, format='json',
        )

    def test_approve_applies_the_nomination(self):
        response = self.decide()
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body['status'], N.STATUS_COMPLETED)
        self.assertEqual(body['organization']['assurance_level'], 'ENHANCED')
        self.assertEqual(self.role_of(EDITOR), OWNER)
        stored = N.objects.get(pk=self.nomination.pk)
        self.assertEqual((stored.reviewed_by, stored.review_reason), (self.reviewer, 'authority_confirmed'))
        entry = AuditLog.objects.get(action='ORG_PRIMARY_ADMIN_NOMINATION_REVIEWED')
        self.assertIn('decision=approve; review_reason=authority_confirmed', entry.details)
        self.assertEqual(entry.actor, self.reviewer)
        self.assertEqual(self.decide().json()['code'], 'nomination_not_pending')

    def test_reject_changes_no_role(self):
        response = self.decide('REJECT', 'authority_not_established')
        self.assertEqual(response.json()['status'], N.STATUS_REJECTED)
        self.assertEqual(self.role_of(EDITOR), EDITOR)
        self.assertIn('decision=reject', AuditLog.objects.get(action='ORG_PRIMARY_ADMIN_NOMINATION_REVIEWED').details)

    def test_permission_is_required_is_staff_is_not_enough(self):
        for user in (make_user('simple', is_staff=True), self.owner,
                     staff_with('view_primaryadminnomination', 'set_assurance_level', label='voir')):
            response = self.decide(staff=user)
            self.assertEqual((response.status_code, response.json()['code']), (403, DENY_PERMISSION))
            self.assertEqual(login(user).get(STAFF).status_code, 403)
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_interest_conflicts_are_refused_and_journaled(self):
        conflicted = []
        member = staff_with('review_primaryadminnomination', label='membre-verif')
        Membership.objects.create(organization=self.org, user=member, role=ANALYST)
        conflicted.append(member)
        former = staff_with('review_primaryadminnomination', label='ancien-verif')
        Membership.objects.create(organization=self.org, user=former, role=ANALYST, status=Membership.STATUS_REVOKED)
        conflicted.append(former)
        for codename_holder in (self.owner, self.users[EDITOR]):  # initiateur, cible
            codename_holder.user_permissions.add(Permission.objects.get(codename='review_primaryadminnomination'))
            conflicted.append(self.fresh(codename_holder))
        for user in conflicted:
            with self.subTest(user=user.email):
                response = self.decide(staff=user)
                self.assertEqual((response.status_code, response.json()['code']), (403, DENY_PERMISSION))
        self.assertEqual(AuditLog.objects.filter(action='ORG_PRIMARY_ADMIN_NOMINATION_REVIEW_DENIED').count(), 4)
        self.assertEqual(self.status_of(self.nomination), N.STATUS_PENDING_REVIEW)

    def test_field_errors_and_unknown_nomination(self):
        self.assertIn('decision', self.decide(decision='MAYBE').json())
        self.assertIn('reason_code', self.decide(reason='parce que').json())
        response = login(self.reviewer).post(
            f'{STAFF}00000000-0000-0000-0000-000000000000/decision/',
            {'decision': 'APPROVE', 'reason_code': 'other'}, format='json',
        )
        self.assertEqual((response.status_code, response.json()['code']), (404, 'nomination_not_found'))

    def test_a_nomination_still_awaiting_acceptance_cannot_be_reviewed(self):
        pending = self.nominate(target_role=ANALYST)
        self.assertEqual(self.decide(nomination=pending).json()['code'], 'nomination_not_pending')
        self.assertEqual(self.role_of(ANALYST), ANALYST)

    def test_approval_revalidates_the_initiator(self):
        Sanction.objects.create(user=self.owner, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        self.assertEqual(self.decide().json()['code'], 'nomination_not_pending')
        stored = N.objects.get(pk=self.nomination.pk)
        self.assertEqual((stored.status, stored.void_reason), (N.STATUS_VOID, 'initiator_lost_authority'))
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_approval_refused_while_the_organization_is_suspended_or_the_target_unavailable(self):
        Organization.objects.filter(pk=self.org.pk).update(status=Organization.STATUS_SUSPENDED)
        self.assertEqual(self.decide().json()['code'], DENY_SECURITY)
        Organization.objects.filter(pk=self.org.pk).update(status=Organization.STATUS_ACTIVE)
        User.objects.filter(pk=self.users[EDITOR].pk).update(is_active=False)
        self.assertEqual(self.decide().json()['code'], 'user_unavailable')
        self.assertEqual(self.status_of(self.nomination), N.STATUS_PENDING_REVIEW)

    def test_staff_queue_lists_pending_reviews_with_the_organization(self):
        self.nominate(target_role=ANALYST)  # en attente d'acceptation : absente de la file
        body = login(self.reviewer).get(STAFF).json()
        self.assertEqual(body['count'], 1)
        row = body['results'][0]
        self.assertEqual(set(row), NOMINATION_KEYS | {'organization', 'reviewer_conflict'})
        self.assertFalse(row['reviewer_conflict'])
        self.assertEqual(set(row['organization']), {'id', 'name', 'org_type', 'assurance_level'})
        self.assertFalse(row['can_cancel'] or row['is_mine'] or row['is_target_me'])
        self.assertEqual(login(self.reviewer).get(STAFF, {'status': 'INCONNU'}).status_code, 400)


# --- D7 et changement de rôle --------------------------------------------------------------------------------------

class RoleChangeTests(Base):
    def patch(self, actor, membership, **body):
        return login(actor).patch(url_member(self.org, membership), body, format='json')

    def test_patch_owner_is_refused_after_authorization_and_before_reauthentication(self):
        response = self.patch(self.owner, self.memberships[EDITOR], role=OWNER, confirm=True, password='faux')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'use_primary_admin_nomination'))
        self.assertFalse(AuditLog.objects.filter(action='ORG_SENSITIVE_REAUTH_FAILED').exists())
        self.assertEqual(self.role_of(EDITOR), EDITOR)
        response = self.patch(self.users[ADMIN], self.memberships[EDITOR], role=OWNER)
        self.assertEqual(response.json()['code'], DENY_PERMISSION)
        response = self.patch(self.users[EDITOR], self.memberships[ANALYST], role=OWNER)
        self.assertEqual(response.json()['code'], DENY_PERMISSION)
        response = self.patch(self.owner, self.memberships[OWNER], role=OWNER)  # même rôle : aussi refusé
        self.assertEqual(response.json()['code'], 'use_primary_admin_nomination')

    def test_internal_paths_never_grant_owner(self):
        self.assertRaisesCode(
            'use_primary_admin_nomination', services.change_member_role, self.owner, self.org.pk,
            self.users[EDITOR].pk, OWNER,
        )
        self.assertRaisesCode(
            'use_primary_admin_nomination', services.add_member, self.owner, self.org.pk, self.outsider.pk, OWNER,
        )
        self.assertRaisesCode(
            DENY_PERMISSION, services.change_member_role, self.users[ADMIN], self.org.pk, self.users[EDITOR].pk, OWNER,
        )
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_transfer_ownership_route_is_gone(self):
        response = login(self.owner).post(
            f'{ORGS}{self.org.pk}/transfer-ownership/',
            {'membership_id': str(self.memberships[ADMIN].pk), 'confirm': True, 'password': PASSWORD}, format='json',
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(hasattr(services, 'transfer_ownership'))
        self.assertFalse(hasattr(services, 'transfer_ownership_to'))

    def test_standard_org_demotion_of_another_owner_notifies_the_remaining_owners(self):
        second, second_membership = self.add_owner('owner-2')
        third, _ = self.add_owner('owner-3')
        response = self.patch(self.owner, second_membership, role=ADMIN, confirm=True, password=PASSWORD)
        self.assertEqual(response.status_code, 200, response.content)
        dispatch_outbox_now()
        notified = set(Notification.objects.filter(title='Administrateur principal modifié').values_list(
            'user_id', flat=True,
        ))
        self.assertEqual(notified, {third.pk})  # ni l'auteur, ni la personne (prévenue par « Votre rôle a changé »)
        self.assertTrue(Notification.objects.filter(user=second, title='Votre rôle a changé').exists())
        content = Notification.objects.get(user=third, title='Administrateur principal modifié').content
        self.assertNotIn('Nom', content)

    def test_enhanced_org_refuses_demoting_another_owner_before_reauthentication(self):
        self.enhance()
        _, second_membership = self.add_owner()
        response = self.patch(self.owner, second_membership, role=ADMIN, confirm=True, password='faux')
        self.assertEqual(
            (response.status_code, response.json()['code']), (409, 'primary_admin_change_requires_verification'),
        )
        self.assertFalse(AuditLog.objects.filter(action='ORG_SENSITIVE_REAUTH_FAILED').exists())
        self.assertEqual(self.role_of(second_membership), OWNER)
        self.assertRaisesCode(
            'primary_admin_change_requires_verification', services.change_member_role, self.owner, self.org.pk,
            second_membership.user_id, ADMIN,
        )

    def test_sensitive_category_counts_as_enhanced_for_d7(self):
        category = Category.objects.create(name='Mobile Money')
        HighAssuranceCategory.objects.create(category_id=category.pk, level=Organization.ASSURANCE_ENHANCED)
        OrganizationCategory.objects.create(organization=self.org, category_id=category.pk)
        _, second_membership = self.add_owner()
        response = self.patch(self.owner, second_membership, role=ADMIN, confirm=True, password=PASSWORD)
        self.assertEqual(response.json()['code'], 'primary_admin_change_requires_verification')

    def test_self_demotion_stays_possible_in_an_enhanced_org_under_last_owner(self):
        self.enhance()
        response = self.patch(self.owner, self.memberships[OWNER], role=ADMIN, confirm=True, password=PASSWORD)
        self.assertEqual(response.json()['code'], 'last_owner')
        self.add_owner()
        response = self.patch(self.owner, self.memberships[OWNER], role=ADMIN, confirm=True, password=PASSWORD)
        self.assertEqual(response.status_code, 200, response.content)


# --- Niveau d'assurance ---------------------------------------------------------------------------------------------

class AssuranceLevelTests(Base):
    def test_only_the_verification_permission_sets_it_with_a_closed_reason_and_audit(self):
        self.assertRaisesCode(
            DENY_PERMISSION, services.set_organization_assurance_level,
            staff_with('suspend_organization', label='admin-plateforme'), self.org.pk, 'ENHANCED', 'other',
        )
        reviewer = staff_with('set_assurance_level', label='verif-niveau')
        with self.assertRaises(Exception):
            services.set_organization_assurance_level(reviewer, self.org.pk, 'GOLD', 'other')
        with self.assertRaises(Exception):
            services.set_organization_assurance_level(reviewer, self.org.pk, 'ENHANCED', 'paid')
        services.set_organization_assurance_level(reviewer, self.org.pk, 'ENHANCED', 'public_entity')
        self.assertEqual(Organization.objects.get(pk=self.org.pk).assurance_level, 'ENHANCED')
        entry = AuditLog.objects.get(action='ORG_ASSURANCE_LEVEL_CHANGED')
        self.assertEqual(entry.details, 'old=STANDARD; new=ENHANCED; reason=public_entity')
        services.set_organization_assurance_level(reviewer, self.org.pk, 'STANDARD', 'documents_reviewed')
        self.assertEqual(Organization.objects.get(pk=self.org.pk).assurance_level, 'STANDARD')

    def test_interest_conflict(self):
        reviewer = staff_with('set_assurance_level', label='verif-membre')
        Membership.objects.create(organization=self.org, user=reviewer, role=MEMBER)
        self.assertRaisesCode(
            'interest_conflict', services.set_organization_assurance_level, reviewer, self.org.pk, 'ENHANCED', 'other',
        )
        self.assertTrue(AuditLog.objects.filter(action='ORG_ASSURANCE_LEVEL_DENIED').exists())

    def test_a_sensitive_category_raises_it_and_removing_it_never_lowers_it(self):
        category = Category.objects.create(name='Télécoms')
        HighAssuranceCategory.objects.create(category_id=category.pk, level=Organization.ASSURANCE_ENHANCED)
        services.update_organization(self.owner, self.org.pk, category_ids=[str(category.pk)])
        self.assertEqual(Organization.objects.get(pk=self.org.pk).assurance_level, 'ENHANCED')
        entry = AuditLog.objects.get(action='ORG_ASSURANCE_LEVEL_CHANGED')
        self.assertIsNone(entry.actor)
        self.assertIn('reason=category', entry.details)
        services.update_organization(self.owner, self.org.pk, category_ids=[])
        self.assertEqual(Organization.objects.get(pk=self.org.pk).assurance_level, 'ENHANCED')

    def test_creation_with_a_sensitive_category_is_enhanced(self):
        category = Category.objects.create(name='Ministères')
        HighAssuranceCategory.objects.create(category_id=category.pk, level=Organization.ASSURANCE_PRE_VERIFICATION)
        organization = services.create_organization(make_user('ministre'), 'Ministère', 'ENTREPRISE',
                                                     category_ids=[str(category.pk)])
        self.assertEqual(organization.assurance_level, 'PRE_VERIFICATION')

    def test_never_exposed_to_members_or_the_public(self):
        self.enhance()
        responses = [
            login(self.owner).get(f'{ORGS}{self.org.pk}/internal/'),
            login(self.owner).get('/api/v1/accounts/contexts/'),
            APIClient().get(ORGS),
            login(self.owner).get(f'{ORGS}limits/'),
        ]
        for response in responses:
            text = json.dumps(response.json())
            self.assertNotIn('assurance', text)
            self.assertNotIn('ENHANCED', text)


# --- Expiration, purge ----------------------------------------------------------------------------------------------

class ExpirationTests(Base):
    def test_the_hourly_command_expires_and_notifies_then_purges(self):
        nomination = self.nominate()
        N.objects.filter(pk=nomination.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        call_command('expire_invitations', verbosity=0)
        self.assertEqual(self.status_of(nomination), N.STATUS_EXPIRED)
        entry = AuditLog.objects.get(action='ORG_PRIMARY_ADMIN_NOMINATION_EXPIRED')
        self.assertIsNone(entry.actor)
        call_command('expire_invitations', verbosity=0)  # idempotente
        self.assertEqual(AuditLog.objects.filter(action='ORG_PRIMARY_ADMIN_NOMINATION_EXPIRED').count(), 1)
        dispatch_outbox_now()
        self.assertTrue(Notification.objects.filter(user=self.owner, content__contains='a expiré').exists())
        old = timezone.now() - timedelta(days=IdentitySettings.get_solo().invitation_history_days + 1)
        N.objects.filter(pk=nomination.pk).update(closed_at=old)
        call_command('expire_invitations', verbosity=0)
        self.assertFalse(N.objects.filter(pk=nomination.pk).exists())
        self.assertTrue(AuditLog.objects.filter(target_id=nomination.pk).exists())  # l'audit reste


# --- Notifications ---------------------------------------------------------------------------------------------

class NotificationTests(Base):
    def test_request_notifies_the_target_and_every_other_primary_admin_without_names(self):
        co_owner, _ = self.add_owner()
        User.objects.filter(pk=self.owner.pk).update(full_name=SECRET_NAME)
        self.nominate()
        dispatch_outbox_now()
        target_note = Notification.objects.get(user=self.users[EDITOR])
        self.assertEqual(target_note.content, "Vous êtes proposé(e) comme administrateur principal de « Atelier Gouvernance ».")
        self.assertEqual(target_note.link, f'/organizations/{self.org.pk}/team')
        co_note = Notification.objects.get(user=co_owner)
        self.assertIn("Une nomination d'administrateur principal est en cours", co_note.content)
        self.assertFalse(Notification.objects.filter(user=self.owner).exists())  # l'auteur n'est pas notifié
        for note in Notification.objects.all():
            self.assertNotIn('Zénobie', note.content)

    def test_completion_by_the_target_notifies_initiator_and_owners_not_the_target(self):
        nomination = self.nominate()
        dispatch_outbox_now()
        Notification.objects.all().delete()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        dispatch_outbox_now()
        self.assertTrue(Notification.objects.filter(user=self.owner, content__contains='a abouti').exists())
        self.assertFalse(Notification.objects.filter(user=self.users[EDITOR]).exists())

    def test_no_personal_data_in_events_and_audit(self):
        User.objects.filter(pk=self.users[EDITOR].pk).update(full_name=SECRET_NAME, phone=SECRET_PHONE)
        nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        blob = json.dumps(list(OutboxEvent.objects.values_list('payload', flat=True))) + ' '.join(
            AuditLog.objects.values_list('details', flat=True),
        )
        for secret in (SECRET_NAME, SECRET_PHONE, self.users[EDITOR].email, PASSWORD + '"'):
            self.assertNotIn(secret, blob)


# --- Groupe Vérification, admin, réglages ----------------------------------------------------------------------

class VerificationGroupTests(TestCase):
    def setUp(self):
        call_command('setup_roles', verbosity=0)

    def codes(self, name):
        return set(Group.objects.get(name=name).permissions.values_list('codename', flat=True))

    def test_the_decisions_belong_to_the_verification_group_only(self):
        verification = self.codes('Vérification')
        for codename in ('review_primaryadminnomination', 'set_assurance_level', 'review_organization_creation',
                         'change_creation_review_settings', 'add_highassurancecategory',
                         'view_organizationcreationreview'):
            self.assertIn(codename, verification)
            for other in ('Administrateur', 'Modérateur'):
                self.assertNotIn(codename, self.codes(other), (other, codename))
        self.assertNotIn('change_identitysettings', verification)

    def test_settings_admin_splits_the_fields_by_permission(self):
        model_admin = IdentitySettingsAdmin(IdentitySettings, admin.site)

        counter = []

        def request_for(*groups):
            counter.append(1)
            user = make_user(f"groupe-{len(counter)}", is_staff=True)
            for name in groups:
                user.groups.add(Group.objects.get(name=name))
            request = RequestFactory().get('/')
            request.user = User.objects.get(pk=user.pk)
            return request

        administrator = model_admin.get_readonly_fields(request_for('Administrateur'))
        for field in IdentitySettings.CREATION_REVIEW_FIELDS:
            self.assertIn(field, administrator)
        self.assertNotIn('invitation_ttl_days', administrator)
        verification = model_admin.get_readonly_fields(request_for('Vérification'))
        for field in IdentitySettings.CREATION_REVIEW_FIELDS:
            self.assertNotIn(field, verification)
        self.assertIn('invitation_ttl_days', verification)
        self.assertIn('primary_admin_nomination_ttl_days', verification)
        self.assertTrue(model_admin.has_change_permission(request_for('Vérification')))
        self.assertFalse(model_admin.has_change_permission(request_for('Modérateur')))

    def test_verification_member_changes_a_threshold_through_the_admin_and_it_is_journaled(self):
        user = make_user('verif-reglage', is_staff=True)
        user.groups.add(Group.objects.get(name='Vérification'))
        row = IdentitySettings.get_solo()
        self.client.force_login(user)
        data = {field: getattr(row, field) for field in IdentitySettings.CREATION_REVIEW_FIELDS}
        data['org_creation_review_threshold'] = row.org_creation_review_threshold + 1
        response = self.client.post(f'/admin/identity/identitysettings/{row.pk}/change/', data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(IdentitySettings.get_solo().org_creation_review_threshold, row.org_creation_review_threshold + 1)
        self.assertTrue(AuditLog.objects.filter(action='SETTINGS_CHANGED', actor=user).exists())

    def test_review_queues_are_scoped(self):
        held = Organization.objects.create(
            name='Retenue', org_type='ONG', creation_review_status=Organization.CREATION_REVIEW_PENDING,
        )
        Organization.objects.create(name='Normale', org_type='ONG')
        queue = OrganizationCreationReviewAdmin(OrganizationCreationReview, admin.site)
        request = RequestFactory().get('/')
        request.user = User.objects.create_superuser(email='root@example.com', password='x', full_name='Root')
        self.assertEqual(list(queue.get_queryset(request).values_list('pk', flat=True)), [held.pk])
        nominations = PrimaryAdminNominationAdmin(PrimaryAdminNomination, admin.site)
        plain = make_user('plain-staff', is_staff=True)
        plain.user_permissions.add(Permission.objects.get(codename='view_primaryadminnomination'))
        request.user = User.objects.get(pk=plain.pk)
        self.assertNotIn('approve_selected', nominations.get_actions(request))
        verif = make_user('verif-actions', is_staff=True)
        verif.groups.add(Group.objects.get(name='Vérification'))
        request.user = User.objects.get(pk=verif.pk)
        self.assertIn('approve_selected', nominations.get_actions(request))
        for field in ('target_user', 'initiated_by', 'reviewed_by', 'target_membership'):
            self.assertIn(field, nominations.exclude)


# --- Plafond technique journalisé (report B8, point b) ---------------------------------------------------------

class HardLimitJournalTests(Base):
    def test_add_member_refusal_at_the_hard_limit_is_journaled_outside_the_transaction(self):
        IdentitySettings.objects.filter(pk=IdentitySettings.get_solo().pk).update(max_memberships_hard_limit=1)
        busy = make_user('occupe')
        Membership.objects.create(organization=Organization.objects.create(name='X', org_type='ONG'), user=busy,
                                  role=EDITOR)
        self.assertRaisesCode('user_unavailable', services.add_member, self.owner, self.org.pk, busy.pk, EDITOR)
        self.assertTrue(AuditLog.objects.filter(action='ORG_CREATION_REFUSED_ACCOUNT_REVIEW', target_id=busy.pk).exists())

    def test_confirmation_refusal_at_the_hard_limit_is_journaled(self):
        from .invitations import _code_hash
        busy = make_user('occupe-confirm')
        Membership.objects.create(organization=Organization.objects.create(name='Y', org_type='ONG'), user=busy,
                                  role=EDITOR)
        now = timezone.now()
        invitation = OrganizationInvitation.objects.create(
            organization=self.org, role=ADMIN, token_hash='a' * 64, created_by=self.owner,
            expires_at=now + timedelta(days=1), status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION,
            accepted_by=busy, accepted_at=now, confirmation_expires_at=now + timedelta(hours=1),
        )
        OrganizationInvitation.objects.filter(pk=invitation.pk).update(confirmation_code_hash=_code_hash(invitation.pk, '123456'))
        IdentitySettings.objects.filter(pk=IdentitySettings.get_solo().pk).update(max_memberships_hard_limit=1)
        self.assertRaisesCode(
            'user_unavailable', services.confirm_invitation, self.owner, self.org.pk, invitation.pk,
            confirm=True, password=PASSWORD, code='123456',
        )
        self.assertTrue(AuditLog.objects.filter(action='ORG_CREATION_REFUSED_ACCOUNT_REVIEW', target_id=busy.pk).exists())
        self.assertEqual(
            OrganizationInvitation.objects.get(pk=invitation.pk).status, OrganizationInvitation.STATUS_AWAITING_CONFIRMATION,
        )


# --- Règles 2, 3 : ni plan, ni paiement -------------------------------------------------------------------------

class NoCommercialRightTests(TestCase):
    def test_no_governance_service_takes_a_plan_or_a_price(self):
        forbidden = ('plan', 'price', 'prix', 'entitlement', 'payment', 'paiement', 'subscription')
        for name, func in inspect.getmembers(governance, inspect.isfunction):
            if func.__module__ != governance.__name__:
                continue
            for parameter in inspect.signature(func).parameters:
                self.assertFalse(any(word in parameter.lower() for word in forbidden), (name, parameter))


# --- Corrections de la relecture et de l'audit S4 (L1-01-B9) ------------------------------------------------------

def verification_superuser(label, in_group=True):
    user = User.objects.create_superuser(email=f'{label}@example.com', password=PASSWORD, full_name=f'Nom {label}')
    if in_group:
        call_command('setup_roles', verbosity=0)
        user.groups.add(Group.objects.get(name='Vérification'))
    return User.objects.get(pk=user.pk)


class CategoryLevelPersistenceTests(Base):
    """MAJEURE S4 : le niveau stocké ne baisse jamais par le retrait d'une catégorie ni par une modification de la
    liste des catégories sensibles ; seul `set_organization_assurance_level` l'abaisse."""

    def setUp(self):
        super().setUp()
        self.category = Category.objects.create(name='Mobile Money S4')
        OrganizationCategory.objects.create(organization=self.org, category_id=self.category.pk)
        self.root = verification_superuser('racine-s4')
        self.client.force_login(self.root)

    def stored(self):
        return Organization.objects.get(pk=self.org.pk).assurance_level

    def inscribe(self, level='ENHANCED'):
        response = self.client.post('/admin/identity/highassurancecategory/add/', {
            'category_id': str(self.category.pk), 'level': level, 'note': '',
        })
        self.assertEqual(response.status_code, 302)
        return HighAssuranceCategory.objects.get(category_id=self.category.pk)

    def test_inscription_raises_the_stored_level_and_the_open_nominations(self):
        nomination = self.nominate()
        self.assertFalse(nomination.requires_review)
        self.inscribe()
        self.assertEqual(self.stored(), 'ENHANCED')
        self.assertTrue(N.objects.get(pk=nomination.pk).requires_review)
        entry = AuditLog.objects.get(action='ORG_ASSURANCE_LEVEL_CHANGED')
        self.assertEqual(entry.details, 'old=STANDARD; new=ENHANCED; reason=category')
        self.assertTrue(AuditLog.objects.filter(action='HIGH_ASSURANCE_CATEGORY_CHANGED').exists())

    def test_an_administrator_removing_the_category_cannot_leave_enhanced_verification(self):
        # Inscrite sans passer par le service (`bulk_create` n'émet aucun signal) : état d'avant la correction.
        HighAssuranceCategory.objects.bulk_create([HighAssuranceCategory(category_id=self.category.pk, level='ENHANCED')])
        self.assertEqual(self.stored(), 'STANDARD')  # état d'avant la correction : seul l'effectif était renforcé
        services.update_organization(self.users[ADMIN], self.org.pk, category_ids=[])
        self.assertEqual(self.stored(), 'ENHANCED')
        self.assertTrue(self.nominate().requires_review)
        _, second = self.add_owner()
        response = login(self.owner).patch(
            url_member(self.org, second), {'role': ADMIN, 'confirm': True, 'password': PASSWORD}, format='json',
        )
        self.assertEqual(response.json()['code'], 'primary_admin_change_requires_verification')

    def test_lowering_or_deleting_the_category_keeps_the_acquired_level(self):
        row = self.inscribe('PRE_VERIFICATION')
        Organization.objects.filter(pk=self.org.pk).update(assurance_level='STANDARD')  # niveau non persisté
        response = self.client.post(f'/admin/identity/highassurancecategory/{row.pk}/change/', {
            'category_id': str(self.category.pk), 'level': 'ENHANCED', 'note': '',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.stored(), 'PRE_VERIFICATION')
        Organization.objects.filter(pk=self.org.pk).update(assurance_level='STANDARD')
        response = self.client.post(f'/admin/identity/highassurancecategory/{row.pk}/delete/', {'post': 'yes'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(HighAssuranceCategory.objects.exists())
        self.assertEqual(self.stored(), 'ENHANCED')  # niveau effectif au moment de la suppression
        services.update_organization(self.owner, self.org.pk, category_ids=[])
        self.assertEqual(self.stored(), 'ENHANCED')
        verifier = staff_with('set_assurance_level', label='verif-abaisse')
        services.set_organization_assurance_level(verifier, self.org.pk, 'STANDARD', 'documents_reviewed')
        self.assertEqual(self.stored(), 'STANDARD')  # seul chemin d'abaissement

    def legacy_row(self, level='PRE_VERIFICATION'):
        """Catégorie inscrite sans que le niveau stocké ait été relevé."""
        HighAssuranceCategory.objects.bulk_create([HighAssuranceCategory(category_id=self.category.pk, level=level)])
        self.assertEqual(self.stored(), 'STANDARD')
        return HighAssuranceCategory.objects.get(category_id=self.category.pk)

    def test_direct_orm_deletion_keeps_the_level_and_is_audited(self):
        for label, delete in (
            ('instance', lambda row: row.delete()),
            ('queryset', lambda row: HighAssuranceCategory.objects.filter(pk=row.pk).delete()),
        ):
            with self.subTest(label):
                Organization.objects.filter(pk=self.org.pk).update(assurance_level='STANDARD')
                AuditLog.objects.all().delete()
                delete(self.legacy_row())
                self.assertFalse(HighAssuranceCategory.objects.exists())
                self.assertEqual(self.stored(), 'PRE_VERIFICATION')
                self.assertTrue(AuditLog.objects.filter(action='ORG_ASSURANCE_LEVEL_CHANGED').exists())
                self.assertIsNone(AuditLog.objects.get(action='HIGH_ASSURANCE_CATEGORY_DELETED').actor)

    def test_direct_orm_changes_keep_the_level(self):
        other = Category.objects.create(name='Autre S4')

        def save(row):
            row.category_id = other.pk
            row.save()

        for label, change in (
            ('save', save),
            ('update', lambda row: HighAssuranceCategory.objects.filter(pk=row.pk).update(level='ENHANCED')),
            ('bulk_update', lambda row: (setattr(row, 'level', 'ENHANCED'),
                                         HighAssuranceCategory.objects.bulk_update([row], ['level']))),
        ):
            with self.subTest(label):
                HighAssuranceCategory.objects.all().delete()
                Organization.objects.filter(pk=self.org.pk).update(assurance_level='STANDARD')
                AuditLog.objects.all().delete()
                change(self.legacy_row())
                self.assertEqual(self.stored(), 'PRE_VERIFICATION')
                self.assertTrue(AuditLog.objects.filter(action='HIGH_ASSURANCE_CATEGORY_CHANGED').exists())

    def test_direct_orm_creation_raises_the_stored_level(self):
        HighAssuranceCategory.objects.create(category_id=self.category.pk, level='ENHANCED')
        self.assertEqual(self.stored(), 'ENHANCED')

    def test_superuser_outside_the_group_cannot_change_the_review_thresholds(self):
        model_admin = IdentitySettingsAdmin(IdentitySettings, admin.site)
        request = RequestFactory().get('/')
        request.user = verification_superuser('racine-seuils-hors', in_group=False)
        readonly = model_admin.get_readonly_fields(request)
        for field in IdentitySettings.CREATION_REVIEW_FIELDS:
            self.assertIn(field, readonly)
        self.assertNotIn('invitation_ttl_days', readonly)
        row = IdentitySettings.get_solo()
        self.client.force_login(request.user)
        data = {
            f.name: getattr(row, f.name) for f in IdentitySettings._meta.concrete_fields
            if f.editable and not f.primary_key and getattr(row, f.name) is not False
        }
        data['org_creation_review_threshold'] = row.org_creation_review_threshold + 7
        response = self.client.post(f'/admin/identity/identitysettings/{row.pk}/change/', data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            IdentitySettings.get_solo().org_creation_review_threshold, row.org_creation_review_threshold,
        )
        request.user = self.root  # superutilisateur membre du groupe « Vérification »
        self.assertNotIn('org_creation_review_threshold', model_admin.get_readonly_fields(request))

    def test_catch_up_command_is_idempotent_and_audited(self):
        HighAssuranceCategory.objects.bulk_create(
            [HighAssuranceCategory(category_id=self.category.pk, level='PRE_VERIFICATION')],
        )
        nomination = self.nominate()
        N.objects.filter(pk=nomination.pk).update(requires_review=False)
        call_command('persist_assurance_levels', verbosity=0)
        call_command('persist_assurance_levels', verbosity=0)
        self.assertEqual(self.stored(), 'PRE_VERIFICATION')
        self.assertEqual(AuditLog.objects.filter(action='ORG_ASSURANCE_LEVEL_CHANGED').count(), 1)
        self.assertTrue(N.objects.get(pk=nomination.pk).requires_review)
        self.assertEqual(services.persist_all_category_assurance_levels(), 0)


class ReviewFixesS4Tests(Base):
    def post(self, password=PASSWORD, target=EDITOR):
        return login(self.owner).post(url_nominations(self.org), {
            'membership_id': str(self.memberships[target].pk), 'kind': 'PROMOTE', 'confirm': True,
            'password': password,
        }, format='json')

    def test_org_quota_is_counted_only_after_a_successful_reauthentication(self):
        rates = {**SimpleRateThrottle.THROTTLE_RATES, 'nomination_create_org': '1/day'}
        with mock.patch.object(SimpleRateThrottle, 'THROTTLE_RATES', rates):
            for _ in range(2):
                self.assertEqual(self.post(password='faux').status_code, 403)
            self.assertEqual(self.post().status_code, 201)
            self.assertEqual(self.post(target=ANALYST).status_code, 429)

    def test_reauthentication_limiter_on_nomination_creation(self):
        codes = [self.post(password='faux').status_code for _ in range(6)]
        self.assertEqual(codes, [403] * 5 + [429])
        self.assertEqual(self.post().status_code, 429)  # même le bon mot de passe, tant que le délai court
        self.assertFalse(N.objects.exists())

    def test_superuser_must_belong_to_the_verification_group(self):
        self.enhance()
        nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        outsider_root = verification_superuser('racine-hors-groupe', in_group=False)
        self.assertRaisesCode(
            DENY_PERMISSION, services.review_primary_admin_nomination, outsider_root, nomination.pk, 'APPROVE',
            'authority_confirmed',
        )
        self.assertRaisesCode(
            DENY_PERMISSION, services.set_organization_assurance_level, outsider_root, self.org.pk, 'STANDARD', 'other',
        )
        self.assertEqual(login(outsider_root).get(STAFF).status_code, 403)
        member_root = verification_superuser('racine-verif')
        services.review_primary_admin_nomination(member_root, nomination.pk, 'APPROVE', 'authority_confirmed')
        self.assertEqual(self.role_of(EDITOR), OWNER)

    def test_staff_queue_marks_conflicts_and_the_admin_hides_them(self):
        self.enhance()
        nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        reviewer = staff_with('review_primaryadminnomination', 'view_primaryadminnomination', label='verif-ancien')
        Membership.objects.create(organization=self.org, user=reviewer, role=MEMBER, status=Membership.STATUS_REVOKED)
        row = login(reviewer).get(STAFF).json()['results'][0]
        self.assertTrue(row['reviewer_conflict'])
        request = RequestFactory().get('/')
        request.user = reviewer
        queue = PrimaryAdminNominationAdmin(PrimaryAdminNomination, admin.site)
        self.assertFalse(queue.get_queryset(request).exists())
        request.user = staff_with('review_primaryadminnomination', 'view_primaryadminnomination', label='verif-libre')
        self.assertEqual(list(queue.get_queryset(request)), [N.objects.get(pk=nomination.pk)])

    def test_target_may_withdraw_its_acceptance_during_review(self):
        self.enhance()
        nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        response = login(self.users[EDITOR]).post(url_action(self.org, nomination, 'decline'))
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.status_of(nomination), N.STATUS_DECLINED)
        self.assertIn('phase=review', AuditLog.objects.get(action='ORG_PRIMARY_ADMIN_NOMINATION_DECLINED').details)
        reviewer = staff_with('review_primaryadminnomination', label='verif-trop-tard')
        self.assertRaisesCode(
            'nomination_not_pending', services.review_primary_admin_nomination, reviewer, nomination.pk, 'APPROVE',
            'authority_confirmed',
        )
        self.assertEqual(self.role_of(EDITOR), EDITOR)

    def test_failed_completion_leaves_everything_unchanged(self):
        nomination = self.nominate()
        audits, events = AuditLog.objects.count(), OutboxEvent.objects.count()
        error = services.OrganizationError("x", 'last_effective_owner')
        with mock.patch('apps.identity.governance._apply_role_change', side_effect=error):
            response = login(self.users[EDITOR]).post(
                url_action(self.org, nomination, 'accept'), {'confirm': True}, format='json',
            )
        self.assertEqual((response.status_code, response.json()['code']), (409, 'last_effective_owner'))
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)
        self.assertEqual((self.role_of(EDITOR), self.role_of(OWNER)), (EDITOR, OWNER))
        self.assertEqual((AuditLog.objects.count(), OutboxEvent.objects.count()), (audits, events))

    def test_acceptance_requires_an_operational_organization(self):
        nomination = self.nominate()
        with mock.patch('apps.identity.governance.is_organization_operational', return_value=False):
            self.assertRaisesCode(
                DENY_OBJECT_STATE, services.accept_primary_admin_nomination, self.users[EDITOR], self.org.pk,
                nomination.pk, confirm=True,
            )
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_ACCEPTANCE)

    def test_conflict_found_under_the_lock_is_journaled_with_the_same_answer(self):
        self.enhance()
        nomination = self.nominate()
        services.accept_primary_admin_nomination(self.users[EDITOR], self.org.pk, nomination.pk, confirm=True)
        reviewer = staff_with('review_primaryadminnomination', 'set_assurance_level', label='verif-course')
        Membership.objects.create(organization=self.org, user=reviewer, role=MEMBER)  # pour la référence
        first = self.assertRaisesCode(
            DENY_PERMISSION, services.review_primary_admin_nomination, reviewer, nomination.pk, 'APPROVE', 'other',
        )
        Membership.objects.filter(organization=self.org, user=reviewer).delete()
        with mock.patch('apps.identity.governance._staff_interest_conflict', side_effect=[False, True]):
            under_lock = self.assertRaisesCode(
                DENY_PERMISSION, services.review_primary_admin_nomination, reviewer, nomination.pk, 'APPROVE', 'other',
            )
        self.assertEqual(str(first.detail), str(under_lock.detail))
        self.assertEqual(AuditLog.objects.filter(action='ORG_PRIMARY_ADMIN_NOMINATION_REVIEW_DENIED').count(), 2)
        self.assertEqual(self.status_of(nomination), N.STATUS_PENDING_REVIEW)
        with mock.patch('apps.identity.governance._staff_interest_conflict', side_effect=[False, True]):
            self.assertRaisesCode(
                'interest_conflict', services.set_organization_assurance_level, reviewer, self.org.pk, 'STANDARD',
                'other',
            )
        self.assertTrue(AuditLog.objects.filter(action='ORG_ASSURANCE_LEVEL_DENIED').exists())
        self.assertEqual(Organization.objects.get(pk=self.org.pk).assurance_level, 'ENHANCED')

    def test_admin_actions_report_field_errors_and_level_differences(self):
        from rest_framework import serializers as drf_serializers

        from .admin import OrganizationAdmin, _run_each
        model_admin = OrganizationAdmin(Organization, admin.site)
        request = RequestFactory().post('/')
        request.user = verification_superuser('racine-admin')
        request._messages = mock.MagicMock()

        def invalid(_):
            raise drf_serializers.ValidationError({'level': ['x']})

        _run_each(model_admin, request, [self.org], invalid)  # refus compté, pas d'erreur 500
        category = Category.objects.create(name='Banques S4')
        HighAssuranceCategory.objects.create(category_id=category.pk, level='ENHANCED')
        OrganizationCategory.objects.create(organization=self.org, category_id=category.pk)
        with mock.patch.object(model_admin, 'message_user') as message_user:
            model_admin._set_level(
                request, Organization.objects.get(pk=self.org.pk), {'level': 'STANDARD', 'reason_code': 'other'},
            )
        self.assertIn('niveau effectif ENHANCED', message_user.call_args[0][1])

    def test_action_form_keeps_select_across(self):
        from django.template.loader import get_template
        source = get_template('admin/identity/action_form.html').template.source
        self.assertIn('name="select_across"', source)

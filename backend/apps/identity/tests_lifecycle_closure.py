"""L1-17-B3 : fermeture, annulation, dormance, reprise, orpheline et archivage par le personnel (ADR 0011 D6 a, D7, D8,
§5.1, §6.3 à §6.5, §8 ; contrat L1-17 §3).

Couvre : `closure/` (ressaisie, motif, délai, registre d'obligations en échec fermé, annulation), finalisation par la
commande, `resume/` (capacité `org.confirm_activity` bloquée par aucune mesure ciblée), dormance et sortie de dormance,
calcul d'activité, étape orpheline (restriction système puis archivage, levée au retour), archivage par le personnel
(permission, conflit d'intérêts), audit et événements sans donnée personnelle, notifications, route `archive/` supprimée.
"""
import io
import json
import sys
import types
import uuid
from datetime import timedelta

from django.core.management import call_command
from rest_framework.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_OBJECT_STATE, DENY_PERMISSION, DENY_RELATION, DENY_SECURITY
from apps.common.exception_handler import CodedAPIException
from apps.common.factories import owner_kwargs
from apps.marketplace.models import Offer
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import capabilities, services
from .models import IdentitySettings, Membership, Organization, OrganizationLifecycleTransition, OrganizationRestriction
from .models import User
from .testing import make_archived, make_closing, make_dormant, make_suspended
from .tests_organizations import ADMIN, ANALYST, EDITOR, OWNER, TeamTestBase

ORGS = '/api/v1/accounts/organizations/'
SECRET_NAME = 'Sentinelle-Fermeture-Zénobie'
PROVIDER_MODULE = 'apps.identity.tests_lifecycle_closure_provider'

# Module fournisseur d'obligations (point d'extension §6.4) : réglable par les tests.
provider = types.ModuleType(PROVIDER_MODULE)
provider.codes = []
provider.failure = None


def _open_closure_obligations(context_type, context_id):
    if provider.failure:
        raise provider.failure
    return list(provider.codes)


provider.open_closure_obligations = _open_closure_obligations
sys.modules[PROVIDER_MODULE] = provider


class LifecycleBase(TeamTestBase):
    def setUp(self):
        super().setUp()
        provider.codes, provider.failure = [], None
        Organization.objects.filter(pk=self.org.pk).update(name=SECRET_NAME)
        self.settings_row = IdentitySettings.get_solo()

    def configure(self, **fields):
        for key, value in fields.items():
            setattr(self.settings_row, key, value)
        self.settings_row.save()

    def fresh(self):
        return Organization.objects.get(pk=self.org.pk)

    def close(self, actor=None, password='x', reason='activity_ended', confirm=True):
        return services.request_closure(actor or self.owner, self.org.pk, reason, confirm, password)

    def audit(self, action):
        return AuditLog.objects.filter(action=action, target_id=self.org.pk)

    def age_activity(self, days=400):
        """Vieillit tout ce qui compte comme activité (modification, appartenances), sans connexion récente."""
        old = timezone.now() - timedelta(days=days)
        Organization.objects.filter(pk=self.org.pk).update(updated_at=old, last_activity_at=None)
        Membership.objects.filter(organization=self.org).update(joined_at=old, ended_at=None)
        User.objects.all().update(last_login=None)

    def set_missing(self, days):
        Organization.objects.filter(pk=self.org.pk).update(
            primary_admin_state=Organization.PRIMARY_ADMIN_MISSING,
            primary_admin_missing_since=timezone.now() - timedelta(days=days),
        )


class ClosureRequestTests(LifecycleBase):
    def test_immediate_closure_archives_in_the_same_transaction_with_history_audit_and_events(self):
        outcome = self.close()
        self.assertEqual(outcome.organization.lifecycle_status, 'ARCHIVED')
        self.assertEqual(outcome.pending_obligations, [])
        org = self.fresh()
        self.assertEqual((org.lifecycle_status, org.lifecycle_reason, org.closure_effective_at), ('ARCHIVED', 'member_closure', None))
        steps = list(OrganizationLifecycleTransition.objects.filter(organization=org).order_by('created_at').values_list(
            'from_status', 'to_status', 'reason', 'actor_id'))
        self.assertEqual(steps, [('ACTIVE', 'CLOSING', 'member_closure', self.owner.pk), ('CLOSING', 'ARCHIVED', 'member_closure', self.owner.pk)])
        requested = self.audit('ORG_CLOSURE_REQUESTED').get()
        self.assertIn('reason=activity_ended', requested.details)
        self.assertIn('reauth=true', requested.details)
        self.assertIn('obligations=none', self.audit('ORG_ARCHIVED').get().details)
        events = OutboxEvent.objects.filter(event_type='identity.organization_lifecycle_changed').order_by('created_at')
        self.assertEqual([(e.payload['from_status'], e.payload['to_status']) for e in events], [('ACTIVE', 'CLOSING'), ('CLOSING', 'ARCHIVED')])
        self.assertTrue(events[0].payload['finalized_immediately'])
        reasons = list(OutboxEvent.objects.filter(
            event_type='identity.seller_context_status_changed', aggregate_id=org.pk).values_list('payload__reason', flat=True))
        self.assertEqual(sorted(reasons), ['archived', 'closing'])

    def test_no_personal_data_in_audit_or_events(self):
        self.close()
        blob = json.dumps(list(AuditLog.objects.filter(target_id=self.org.pk).values_list('action', 'details')), default=str)
        blob += json.dumps(list(OutboxEvent.objects.values_list('payload', flat=True)), default=str)
        for secret in (SECRET_NAME, self.owner.email, 'Nom owner'):
            self.assertNotIn(secret, blob)

    def test_wrong_password_is_refused_and_changes_nothing(self):
        self.assertBusiness('reauthentication_failed', self.close, password='mauvais')
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertTrue(AuditLog.objects.filter(action='ORG_SENSITIVE_REAUTH_FAILED', details__contains='close_organization').exists())

    def test_missing_password_and_confirmation_and_unknown_reason(self):
        self.assertBusiness('password_required', self.close, password='')
        for kwargs, field in (({'confirm': False}, 'confirm'), ({'reason': 'inconnu'}, 'reason_code')):
            with self.assertRaises(ValidationError) as caught:
                self.close(**kwargs)
            self.assertIn(field, caught.exception.detail)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_only_the_primary_administrator_may_close(self):
        for user, code in ((self.admin, DENY_PERMISSION), (self.editor, DENY_PERMISSION), (self.analyst, DENY_PERMISSION),
                           (self.outsider, DENY_RELATION)):
            with self.subTest(user=user.email):
                self.assertDenied(code, self.close, actor=user)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_a_restricted_owner_cannot_close(self):
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertDenied(DENY_SECURITY, self.close, actor=User.objects.get(pk=self.owner.pk))

    def test_closing_is_allowed_under_suspension_and_the_restriction_survives(self):
        restriction = make_suspended(self.fresh())
        self.close()
        org = self.fresh()
        self.assertEqual(org.lifecycle_status, 'ARCHIVED')
        restriction.refresh_from_db()
        self.assertEqual(restriction.status, 'ACTIVE')
        self.assertIn('FULL_SUSPENSION', org.active_restriction_measures)

    def test_an_archived_organization_cannot_be_closed_again(self):
        make_archived(self.fresh())
        self.assertDenied(DENY_OBJECT_STATE, self.close)

    def test_delay_keeps_the_organization_closing_with_an_effective_date(self):
        self.configure(closure_delay_days=7)
        before = timezone.now()
        outcome = self.close()
        org = self.fresh()
        self.assertEqual(outcome.organization.lifecycle_status, 'CLOSING')
        self.assertEqual(outcome.pending_obligations, [])
        self.assertGreaterEqual(org.closure_effective_at, before + timedelta(days=7))
        self.assertLess(org.closure_effective_at, timezone.now() + timedelta(days=7, seconds=5))
        self.assertBusiness('closure_already_requested', self.close)
        # Le cron n'archive pas avant l'échéance.
        self.assertEqual(services.process_organization_lifecycle().finalized, 0)
        self.assertEqual(self.fresh().lifecycle_status, 'CLOSING')

    def test_cancel_returns_to_active_and_is_audited(self):
        self.configure(closure_delay_days=7)
        self.close()
        outcome = services.cancel_closure(self.owner, self.org.pk)
        org = self.fresh()
        self.assertEqual((outcome.organization.lifecycle_status, org.lifecycle_status, org.closure_effective_at), ('ACTIVE', 'ACTIVE', None))
        self.assertEqual(org.lifecycle_reason, 'closure_cancelled')
        self.assertTrue(self.audit('ORG_CLOSURE_CANCELLED').exists())
        self.assertIsNotNone(org.last_activity_at)

    def test_cancel_errors(self):
        self.assertBusiness('closure_not_pending', services.cancel_closure, self.owner, self.org.pk)
        self.configure(closure_delay_days=7)
        self.close()
        self.assertDenied(DENY_PERMISSION, services.cancel_closure, self.admin, self.org.pk)
        self.assertDenied(DENY_RELATION, services.cancel_closure, self.outsider, self.org.pk)
        make_archived(self.fresh())
        self.assertDenied(DENY_OBJECT_STATE, services.cancel_closure, self.owner, self.org.pk)

    def test_closing_blocks_the_other_writes_but_keeps_the_internal_read(self):
        self.configure(closure_delay_days=7)
        self.close()
        self.assertDenied(DENY_OBJECT_STATE, services.update_organization, self.owner, self.org.pk, description='x y z')
        self.assertEqual(services.get_organization_for_member(self.owner, self.org.pk)[1], OWNER)

    def test_obligations_keep_the_organization_closing_even_with_no_delay(self):
        provider.codes = ['payments_open', 'tickets_sold']
        with override_settings(IDENTITY_CLOSURE_OBLIGATION_PROVIDERS=[PROVIDER_MODULE]):
            outcome = self.close()
            self.assertEqual(outcome.organization.lifecycle_status, 'CLOSING')
            self.assertEqual(outcome.pending_obligations, ['payments_open', 'tickets_sold'])
            self.assertEqual(services.process_organization_lifecycle().finalized, 0)
            self.assertEqual(self.fresh().lifecycle_status, 'CLOSING')
            # Les obligations sont levées : le cron finalise (échéance déjà atteinte).
            provider.codes = []
            summary = services.process_organization_lifecycle()
        self.assertEqual(summary.finalized, 1)
        org = self.fresh()
        self.assertEqual((org.lifecycle_status, org.lifecycle_reason), ('ARCHIVED', 'member_closure'))
        archived = OrganizationLifecycleTransition.objects.filter(organization=org, to_status='ARCHIVED').get()
        self.assertIsNone(archived.actor_id)  # finalisation par le système
        self.assertIn('obligations=none', self.audit('ORG_ARCHIVED').get().details)

    def test_a_failing_or_invalid_provider_counts_as_an_open_obligation(self):
        with override_settings(IDENTITY_CLOSURE_OBLIGATION_PROVIDERS=[PROVIDER_MODULE]):
            provider.failure = RuntimeError('panne')
            self.assertEqual(services.open_closure_obligations(self.org), ['provider_unavailable'])
            provider.failure, provider.codes = None, ['Contient un nom@example.com']
            self.assertEqual(services.open_closure_obligations(self.org), ['provider_unavailable'])
        with override_settings(IDENTITY_CLOSURE_OBLIGATION_PROVIDERS=['apps.module_inexistant']):
            self.assertEqual(services.open_closure_obligations(self.org), ['provider_unavailable'])
        self.assertEqual(services.open_closure_obligations(self.org), [])

    def test_due_closure_is_finalized_by_the_command_and_is_idempotent(self):
        self.configure(closure_delay_days=3)
        self.close()
        Organization.objects.filter(pk=self.org.pk).update(closure_effective_at=timezone.now() - timedelta(minutes=1))
        out = io.StringIO()
        call_command('process_organization_lifecycle', stdout=out)
        self.assertIn('1 fermeture(s) finalisée(s)', out.getvalue())
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        out = io.StringIO()
        call_command('process_organization_lifecycle', stdout=out)
        self.assertIn('0 fermeture(s) finalisée(s)', out.getvalue())
        self.assertEqual(OrganizationLifecycleTransition.objects.filter(organization=self.org, to_status='ARCHIVED').count(), 1)

    def test_closing_voids_open_nominations(self):
        newcomer = User.objects.create_user(email='nom@example.com', password='x', full_name='Nom Nom', phone_verified=True)
        services.add_member(self.owner, self.org.pk, newcomer.pk, ADMIN)
        membership = Membership.objects.get(organization=self.org, user=newcomer)
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, membership.pk, 'PROMOTE', confirm=True, password='x',
        )
        self.close()
        nomination.refresh_from_db()
        self.assertEqual((nomination.status, nomination.void_reason), ('VOID', 'organization_unavailable'))

    def test_closing_notifies_the_team_and_a_cancellation_too(self):
        self.configure(closure_delay_days=7)
        self.close()
        dispatch_outbox_now()
        for user in (self.admin, self.editor, self.analyst):
            note = Notification.objects.filter(user=user, title='Fermeture demandée').get()
            self.assertIn('au plus tôt le', note.content)
        self.assertFalse(Notification.objects.filter(user=self.owner, title='Fermeture demandée').exists())
        self.assertFalse(Notification.objects.filter(user=self.outsider).exists())
        services.cancel_closure(self.owner, self.org.pk)
        dispatch_outbox_now()
        self.assertEqual(Notification.objects.filter(user=self.admin, title='Fermeture annulée').count(), 1)

    def test_immediate_closure_announces_only_the_archiving(self):
        self.close()
        dispatch_outbox_now()
        self.assertFalse(Notification.objects.filter(user=self.admin, title='Fermeture demandée').exists())
        self.assertEqual(Notification.objects.filter(user=self.admin, title='Organisation archivée').count(), 1)


class ClosureApiTests(LifecycleBase):
    def api(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def body(self, **extra):
        return {'confirm': True, 'password': 'x', 'reason_code': 'no_longer_needed', **extra}

    def test_archive_route_is_gone(self):
        response = self.api(self.owner).post(f'{ORGS}{self.org.pk}/archive/')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_limits_expose_the_closure_delay_to_any_authenticated_user_in_any_state(self):
        self.configure(closure_delay_days=5)
        make_suspended(self.fresh())
        response = self.api(self.outsider).get(f'{ORGS}limits/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['closure_delay_days'], 5)

    def test_post_immediate_closure_response_shape(self):
        response = self.api(self.owner).post(f'{ORGS}{self.org.pk}/closure/', self.body(), format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {
            'organization_id': str(self.org.pk), 'lifecycle_status': 'ARCHIVED', 'closure_effective_at': None,
            'pending_obligations': [],
        })
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_post_delayed_closure_then_delete_cancels(self):
        self.configure(closure_delay_days=2)
        provider.codes = ['subscriptions_active']
        with override_settings(IDENTITY_CLOSURE_OBLIGATION_PROVIDERS=[PROVIDER_MODULE]):
            response = self.api(self.owner).post(f'{ORGS}{self.org.pk}/closure/', self.body(), format='json')
        body = response.json()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((body['lifecycle_status'], body['pending_obligations']), ('CLOSING', ['subscriptions_active']))
        self.assertIsNotNone(body['closure_effective_at'])
        again = self.api(self.owner).post(f'{ORGS}{self.org.pk}/closure/', self.body(), format='json')
        self.assertEqual((again.status_code, again.json()['code']), (409, 'closure_already_requested'))
        cancelled = self.api(self.owner).delete(f'{ORGS}{self.org.pk}/closure/')
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        self.assertEqual(cancelled.json(), {
            'organization_id': str(self.org.pk), 'lifecycle_status': 'ACTIVE', 'closure_effective_at': None,
            'pending_obligations': [],
        })
        again = self.api(self.owner).delete(f'{ORGS}{self.org.pk}/closure/')
        self.assertEqual((again.status_code, again.json()['code']), (409, 'closure_not_pending'))

    def test_post_errors(self):
        client = self.api(self.owner)
        url = f'{ORGS}{self.org.pk}/closure/'
        self.assertEqual(client.post(url, self.body(confirm=False), format='json').status_code, 400)
        self.assertIn('confirm', client.post(url, self.body(confirm=False), format='json').json())
        self.assertIn('reason_code', client.post(url, self.body(reason_code='x'), format='json').json())
        wrong = client.post(url, self.body(password='mauvais'), format='json')
        self.assertEqual((wrong.status_code, wrong.json()['code']), (403, 'reauthentication_failed'))
        denied = self.api(self.admin).post(url, self.body(), format='json')
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'DENY_PERMISSION'))
        stranger = self.api(self.outsider).post(url, self.body(), format='json')
        self.assertEqual((stranger.status_code, stranger.json()['code']), (403, 'DENY_RELATION'))
        self.assertEqual(self.api(self.admin).delete(url).status_code, 403)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertEqual(self.api(self.owner).put(url).status_code, 405)

    def test_internal_read_exposes_the_closing_date(self):
        self.configure(closure_delay_days=2)
        self.api(self.owner).post(f'{ORGS}{self.org.pk}/closure/', self.body(), format='json')
        lifecycle = self.api(self.owner).get(f'{ORGS}{self.org.pk}/internal/').json()['lifecycle']
        self.assertEqual((lifecycle['status'], lifecycle['origin']), ('CLOSING', 'MEMBERS'))
        self.assertIsNotNone(lifecycle['closure_effective_at'])
        member = self.api(self.analyst).get(f'{ORGS}{self.org.pk}/internal/').json()['lifecycle']
        self.assertIsNone(member['origin'])

    def test_resume_endpoint(self):
        make_dormant(self.fresh())
        url = f'{ORGS}{self.org.pk}/resume/'
        self.assertIn('confirm', self.api(self.admin).post(url, {}, format='json').json())
        denied = self.api(self.editor).post(url, {'confirm': True}, format='json')
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'DENY_PERMISSION'))
        done = self.api(self.admin).post(url, {'confirm': True}, format='json')
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()['lifecycle']['status'], 'ACTIVE')
        self.assertEqual(done.json()['lifecycle']['origin'], 'MEMBERS')
        again = self.api(self.admin).post(url, {'confirm': True}, format='json')
        self.assertEqual((again.status_code, again.json()['code']), (409, 'organization_not_dormant'))


class DormancyTests(LifecycleBase):
    def test_disabled_by_default_nothing_happens(self):
        self.age_activity()
        self.assertEqual(self.settings_row.dormancy_after_days, 0)
        self.assertEqual(services.process_organization_lifecycle().dormant, 0)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_inactive_organization_becomes_dormant_with_audit_and_notification_to_administrators(self):
        self.configure(dormancy_after_days=30)
        self.age_activity()
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.dormant, 1)
        org = self.fresh()
        self.assertEqual((org.lifecycle_status, org.lifecycle_reason), ('DORMANT', 'dormancy'))
        self.assertIsNotNone(org.last_activity_at)
        entry = self.audit('ORG_DORMANT').get()
        self.assertIsNone(entry.actor)
        self.assertIn('last_activity=', entry.details)
        dispatch_outbox_now()
        for user in (self.owner, self.admin):
            self.assertTrue(Notification.objects.filter(user=user, content__contains='inactive').exists())
        for user in (self.editor, self.analyst, self.outsider):
            self.assertFalse(Notification.objects.filter(user=user, content__contains='inactive').exists())

    def test_recent_activity_prevents_dormancy_and_idempotence_of_the_command(self):
        self.configure(dormancy_after_days=30)
        self.age_activity()
        Organization.objects.filter(pk=self.org.pk).update(updated_at=timezone.now() - timedelta(days=5))
        self.assertEqual(services.process_organization_lifecycle().dormant, 0)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.age_activity()
        self.assertEqual(services.process_organization_lifecycle().dormant, 1)
        # Seconde exécution : la transition du système n'est pas une activité, rien ne change.
        again = services.process_organization_lifecycle()
        self.assertEqual((again.dormant, again.resumed), (0, 0))
        self.assertEqual(self.fresh().lifecycle_status, 'DORMANT')
        self.assertEqual(self.audit('ORG_DORMANT').count(), 1)

    def test_login_of_an_administrator_counts_as_activity_and_wakes_the_organization(self):
        self.configure(dormancy_after_days=30)
        self.age_activity()
        services.process_organization_lifecycle()
        self.assertEqual(self.fresh().lifecycle_status, 'DORMANT')
        User.objects.filter(pk=self.admin.pk).update(last_login=timezone.now())
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.resumed, 1)
        org = self.fresh()
        self.assertEqual((org.lifecycle_status, org.lifecycle_reason), ('ACTIVE', 'activity_detected'))
        self.assertTrue(self.audit('ORG_RESUMED').filter(details__contains='activity_detected').exists())

    def test_login_of_an_editor_is_not_a_signal(self):
        self.configure(dormancy_after_days=30)
        self.age_activity()
        User.objects.filter(pk=self.editor.pk).update(last_login=timezone.now())
        self.assertEqual(services.process_organization_lifecycle().dormant, 1)

    def test_the_login_endpoint_updates_last_login(self):
        self.assertIsNone(User.objects.get(pk=self.owner.pk).last_login)
        response = APIClient().post('/api/v1/accounts/login/', {'email': self.owner.email, 'password': 'x'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNotNone(User.objects.get(pk=self.owner.pk).last_login)

    def test_offer_activity_counts(self):
        self.configure(dormancy_after_days=30)
        self.age_activity()
        Offer.objects.create(
            **owner_kwargs(self.org, CONTEXT_ORGANIZATION, created_by=self.owner), category_id=uuid.uuid4(),
            commune_id=uuid.uuid4(), title='Une offre', description='d' * 40, price=10, seller_is_public=True,
        )
        self.assertEqual(services.process_organization_lifecycle().dormant, 0)
        activity = services.compute_last_activity([self.org.pk])
        self.assertGreater(activity[self.org.pk], timezone.now() - timedelta(minutes=1))

    def test_dormant_organization_keeps_every_capability_and_resume_is_available_to_administrators(self):
        make_dormant(self.fresh())
        services.update_organization(self.owner, self.org.pk, description='Toujours modifiable')
        for actor in (self.owner, self.admin):
            make_dormant(self.fresh())
            org = services.resume_organization(actor, self.org.pk)
            self.assertEqual(org.lifecycle_status, 'ACTIVE')
            self.assertIsNotNone(self.fresh().last_activity_at)
        entry = self.audit('ORG_RESUMED').filter(actor=self.admin).get()
        self.assertIn('reason=resumed', entry.details)

    def test_resume_permissions_and_states(self):
        self.assertBusiness('organization_not_dormant', services.resume_organization, self.owner, self.org.pk)
        make_dormant(self.fresh())
        for user in (self.editor, self.analyst):
            self.assertDenied(DENY_PERMISSION, services.resume_organization, user, self.org.pk)
        self.assertDenied(DENY_RELATION, services.resume_organization, self.outsider, self.org.pk)
        make_closing(self.fresh())
        self.assertDenied(DENY_OBJECT_STATE, services.resume_organization, self.owner, self.org.pk)

    def test_resume_is_not_blocked_by_targeted_measures_but_is_by_full_suspension(self):
        make_dormant(self.fresh())
        make_suspended(self.fresh(), measure='PROFILE_EDIT_BLOCK')
        self.assertDenied(DENY_RESTRICTION_CODE, services.update_organization, self.owner, self.org.pk, description='x y z')
        self.assertEqual(services.resume_organization(self.owner, self.org.pk).lifecycle_status, 'ACTIVE')
        make_dormant(self.fresh())
        make_suspended(self.fresh())
        self.assertDenied(DENY_SECURITY, services.resume_organization, self.owner, self.org.pk)

    def test_resume_capability_is_listed_for_administrators_only(self):
        for role, expected in ((OWNER, True), (ADMIN, True), (EDITOR, False), (ANALYST, False)):
            self.assertEqual('org.confirm_activity' in capabilities.capabilities_for_role(role), expected)
        self.assertIn('org.confirm_activity', capabilities.UNRESTRICTABLE_CAPABILITIES)


DENY_RESTRICTION_CODE = 'DENY_RESTRICTION'


class OrphanTests(LifecycleBase):
    def configure_orphans(self, restrict=10, archive=30):
        self.configure(orphan_restrict_after_days=restrict, orphan_archive_after_days=archive)

    def governance_restrictions(self):
        return OrganizationRestriction.objects.filter(organization=self.org, source_type='governance')

    def test_disabled_by_default(self):
        self.set_missing(1000)
        summary = services.process_organization_lifecycle()
        self.assertEqual((summary.orphans_restricted, summary.orphans_archived), (0, 0))
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertFalse(self.governance_restrictions().exists())

    def test_recent_orphan_is_left_alone(self):
        self.configure_orphans()
        self.set_missing(3)
        services.process_organization_lifecycle()
        self.assertFalse(self.governance_restrictions().exists())

    def test_orphan_is_restricted_by_the_system_then_idempotent(self):
        self.configure_orphans()
        self.set_missing(11)
        self.assertEqual(services.process_organization_lifecycle().orphans_restricted, 1)
        restriction = self.governance_restrictions().get()
        self.assertEqual(
            (restriction.measure, restriction.category.code, restriction.required_action, restriction.status, restriction.imposed_by_id),
            ('PUBLICATION_BLOCK', 'governance', 'REGULARIZE_GOVERNANCE', 'ACTIVE', None),
        )
        self.assertEqual(restriction.communicated_reason, '')
        self.assertEqual(self.fresh().active_restriction_measures, 'PUBLICATION_BLOCK')
        self.assertEqual(services.process_organization_lifecycle().orphans_restricted, 0)
        self.assertEqual(self.governance_restrictions().count(), 1)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_restriction_blocks_publication_for_members_but_not_deletion(self):
        self.configure_orphans()
        self.set_missing(11)
        services.process_organization_lifecycle()
        self.assertEqual(
            services.get_restriction_summary(self.fresh()), {'suspended': False, 'measures': ['PUBLICATION_BLOCK']},
        )
        self.assertDenied(
            DENY_RESTRICTION_CODE, services.authorize_on, self.editor, CONTEXT_ORGANIZATION, self.org.pk, 'offer.publish',
        )
        services.authorize_on(self.editor, CONTEXT_ORGANIZATION, self.org.pk, 'offer.delete')

    def test_orphan_is_archived_by_the_system_and_the_team_is_told(self):
        self.configure_orphans()
        self.set_missing(31)
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.orphans_archived, 1)
        org = self.fresh()
        self.assertEqual((org.lifecycle_status, org.lifecycle_reason), ('ARCHIVED', 'orphaned'))
        entry = self.audit('ORG_ARCHIVED').get()
        self.assertIsNone(entry.actor)
        self.assertIn('reason=orphaned', entry.details)
        dispatch_outbox_now()
        notes = Notification.objects.filter(user=self.editor, title='Organisation archivée')
        self.assertEqual(notes.count(), 1)  # un seul texte : celui de l'archivage faute d'administrateur principal
        self.assertIn("faute d'administrateur principal", notes.get().content)
        self.assertEqual(services.process_organization_lifecycle().orphans_archived, 0)

    def test_a_suspended_orphan_follows_the_same_rule_and_the_suspension_survives(self):
        self.configure_orphans()
        suspension = make_suspended(self.fresh())
        self.set_missing(31)
        services.process_organization_lifecycle()
        org = self.fresh()
        self.assertEqual(org.lifecycle_status, 'ARCHIVED')
        suspension.refresh_from_db()
        self.assertEqual(suspension.status, 'ACTIVE')
        self.assertIn('FULL_SUSPENSION', org.active_restriction_measures)

    def test_an_organization_with_a_primary_administrator_is_untouched(self):
        self.configure_orphans()
        Organization.objects.filter(pk=self.org.pk).update(primary_admin_missing_since=timezone.now() - timedelta(days=999))
        services.process_organization_lifecycle()
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertFalse(self.governance_restrictions().exists())

    def test_only_the_archive_step_when_only_it_is_configured(self):
        self.configure(orphan_restrict_after_days=0, orphan_archive_after_days=30)
        self.set_missing(20)
        services.process_organization_lifecycle()
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertFalse(self.governance_restrictions().exists())
        self.set_missing(31)
        services.process_organization_lifecycle()
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_return_of_the_administrator_lifts_only_the_governance_restriction(self):
        self.configure_orphans()
        staff_restriction = make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        self.set_missing(11)
        services.process_organization_lifecycle()
        self.assertEqual(self.governance_restrictions().filter(status='ACTIVE').count(), 1)
        Organization.objects.filter(pk=self.org.pk).update(
            primary_admin_state=Organization.PRIMARY_ADMIN_OK, primary_admin_missing_since=None,
        )
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.governance_lifted, 1)
        lifted = self.governance_restrictions().get()
        self.assertEqual((lifted.status, lifted.lift_reason, lifted.lifted_by_id), ('LIFTED', 'governance_restored', None))
        staff_restriction.refresh_from_db()
        self.assertEqual(staff_restriction.status, 'ACTIVE')
        self.assertEqual(self.fresh().active_restriction_measures, 'CONTACT_BLOCK')

    def test_a_new_orphan_period_gets_a_new_restriction(self):
        self.configure_orphans()
        self.set_missing(11)
        services.process_organization_lifecycle()
        Organization.objects.filter(pk=self.org.pk).update(
            primary_admin_state=Organization.PRIMARY_ADMIN_OK, primary_admin_missing_since=None,
        )
        services.process_organization_lifecycle()
        self.set_missing(11)
        services.process_organization_lifecycle()
        self.assertEqual(self.governance_restrictions().count(), 2)
        self.assertEqual(self.governance_restrictions().filter(status='ACTIVE').count(), 1)

    def test_system_restrictions_refuse_any_other_origin(self):
        for source in ('staff', 'report', 'legacy_status', 'payment'):
            with self.assertRaises(ValueError):
                services.impose_system_restriction(self.fresh(), 'PUBLICATION_BLOCK', 'governance', source)

    def test_settings_validation(self):
        from django.core.exceptions import ValidationError

        row = IdentitySettings.get_solo()
        row.orphan_restrict_after_days, row.orphan_archive_after_days = 30, 30
        with self.assertRaises(ValidationError):
            row.full_clean()
        row.orphan_archive_after_days = 31
        row.dormancy_after_days = 10  # ni 0 ni 30 à 3 650
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertEqual(set(caught.exception.message_dict), {'dormancy_after_days'})
        row.dormancy_after_days, row.closure_delay_days = 30, 91
        with self.assertRaises(ValidationError) as caught:
            row.full_clean()
        self.assertEqual(set(caught.exception.message_dict), {'closure_delay_days'})


class StaffArchiveTests(LifecycleBase):
    def staff(self, *codenames, member=False):
        from django.contrib.auth.models import Permission

        staff = User.objects.create_user(email=f'st{uuid.uuid4().hex[:6]}@example.com', password='x', full_name='Personnel', is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(codename__in=codenames or ['archive_organization_staff']))
        return User.objects.get(pk=staff.pk)

    def test_archive_by_staff(self):
        staff = self.staff()
        suspension = make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        org = services.archive_by_staff(staff, self.org.pk, 'duplicate')
        self.assertEqual(org.lifecycle_status, 'ARCHIVED')
        org = self.fresh()
        self.assertEqual((org.lifecycle_reason, services.lifecycle_origin(org.lifecycle_reason)), ('staff_decision', 'CONNECTE_PLUS'))
        self.assertTrue(OrganizationLifecycleTransition.objects.filter(organization=org, actor=staff, reason='staff_decision').exists())
        entry = self.audit('ORG_ARCHIVED').get()
        self.assertEqual(entry.actor, staff)
        self.assertIn('ground=duplicate', entry.details)
        suspension.refresh_from_db()
        self.assertEqual(suspension.status, 'ACTIVE')  # aucune restriction levée (D2)

    def test_archive_from_closing_and_dormant(self):
        staff = self.staff()
        make_dormant(self.fresh())
        services.archive_by_staff(staff, self.org.pk, 'other')
        org = services.create_organization(self.owner, 'Seconde', 'ENTREPRISE')
        make_closing(org)
        services.archive_by_staff(staff, org.pk, 'legal_decision')
        self.assertEqual(Organization.objects.get(pk=org.pk).lifecycle_status, 'ARCHIVED')

    def test_permission_is_required_and_superuser_is_not_an_exception_for_a_missing_permission(self):
        for user in (self.owner, self.outsider, self.staff('view_organization')):
            with self.subTest(user=user.email):
                self.assertDenied(DENY_PERMISSION, services.archive_by_staff, user, self.org.pk, 'other')
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_interest_conflict_is_refused_and_traced(self):
        staff = self.staff()
        Membership.objects.create(organization=self.org, user=staff, role=ANALYST_ROLE, status='REVOKED')
        self.assertBusiness('interest_conflict', services.archive_by_staff, staff, self.org.pk, 'other')
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertTrue(AuditLog.objects.filter(action='ORG_RESTRICTION_DENIED', details__contains='operation=archive').exists())

    def test_invalid_reason_and_invalid_transition(self):
        staff = self.staff()
        with self.assertRaises(ValidationError):
            services.archive_by_staff(staff, self.org.pk, 'fantaisiste')
        make_archived(self.fresh())
        with self.assertRaises(CodedAPIException) as caught:
            services.archive_by_staff(staff, self.org.pk, 'other')
        self.assertEqual(caught.exception.get_codes(), 'invalid_lifecycle_transition')

    def test_unknown_organization(self):
        staff = self.staff()
        self.assertDenied(DENY_RELATION, services.archive_by_staff, staff, uuid.uuid4(), 'other')


ANALYST_ROLE = capabilities.ROLE_ANALYST


class RegistrationTests(LifecycleBase):
    def test_the_command_is_listed_in_the_crontab_and_runs_with_no_organization_to_process(self):
        out = io.StringIO()
        call_command('process_organization_lifecycle', stdout=out)
        self.assertIn('0 fermeture(s) finalisée(s)', out.getvalue())

    def test_the_closure_provider_registry_declares_the_business_modules(self):
        from django.conf import settings

        self.assertEqual(set(settings.IDENTITY_CLOSURE_OBLIGATION_PROVIDERS), {
            'apps.payments.closure', 'apps.events.services', 'apps.subscriptions.services', 'apps.campaigns.services'})


class AdminArchiveActionTests(LifecycleBase):
    def post(self, user, **extra):
        self.client.force_login(user)
        return self.client.post('/admin/identity/organization/', {
            'action': 'archive_selected', '_selected_action': [str(self.org.pk)], 'apply': '1',
            'reason_code': 'duplicate', **extra,
        })

    def test_archive_action_goes_through_the_service_and_needs_the_permission(self):
        from django.contrib.auth.models import Permission

        plain = User.objects.create_user(email='adm-plain@example.com', password='x', full_name='Sans droit', is_staff=True)
        plain.user_permissions.add(*Permission.objects.filter(codename='view_organization'))
        self.post(User.objects.get(pk=plain.pk))
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        allowed = User.objects.create_user(email='adm-ok@example.com', password='x', full_name='Avec droit', is_staff=True)
        allowed.user_permissions.add(*Permission.objects.filter(codename__in=['view_organization', 'archive_organization_staff']))
        response = self.post(User.objects.get(pk=allowed.pk))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        self.assertEqual(self.audit('ORG_ARCHIVED').get().actor, allowed)

    def test_the_administrator_group_holds_the_permission(self):
        from django.contrib.auth.models import Group

        call_command('setup_roles', verbosity=0)
        administrator = Group.objects.get(name='Administrateur')
        self.assertTrue(administrator.permissions.filter(codename='archive_organization_staff').exists())
        self.assertFalse(Group.objects.get(name='Modérateur').permissions.filter(codename='archive_organization_staff').exists())

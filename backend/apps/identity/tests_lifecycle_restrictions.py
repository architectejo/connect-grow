"""L1-17-B1 : cycle de vie, restrictions et garde d'état des organisations (ADR 0011 §4.2, §6.1, §12 ; contrat L1-17 §0-§1).

- matrice de `organization_gate` (pure, puis par la vraie autorisation `authorize_on`) ;
- classement de TOUTE capacité dans la table des mesures ;
- « lecteur oublié » : recherche statique de l'ancien statut + chaque lecture publique ou interne passe par la garde ;
- aucune fuite de motif, de note interne, d'auteur ou de sanction d'un tiers ;
- pose et levée de la suspension totale (audit, événements, résumé dénormalisé), expiration par la commande planifiée.
"""
import json
import re
from datetime import timedelta
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.identity.testing import archive_as_member
from apps.common.contexts import (
    CONTEXT_ORGANIZATION, DENY_OBJECT_STATE, DENY_PERMISSION, DENY_RELATION, DENY_SECURITY, ContextDenied,
)
from apps.moderation.models import AuditLog, Sanction
from apps.platform_core.models import OutboxEvent

from . import capabilities, lifecycle, services
from .models import Membership, Organization, OrganizationLifecycleTransition, OrganizationRestriction
from .testing import lift_all, make_archived, make_closing, make_dormant, make_suspended, new_org
from .tests_organizations import ADMIN, ANALYST, EDITOR, OWNER, TeamTestBase

ORGS = '/api/v1/accounts/organizations/'
CONTEXTS = '/api/v1/accounts/contexts/'

SUSPENSION_ALLOWED = {'org.leave', 'org.view_restrictions', 'org.archive'}
CLOSING_ALLOWED = {
    'org.view_internal', 'org.leave', 'org.archive', 'org.view_restrictions', 'offer.view_internal', 'stats.view',
    'event.view_internal', 'job.view_internal', 'campaign.view_internal',
}
ARCHIVED_ALLOWED = {'org.leave', 'org.view_restrictions'}
STATES = ('ACTIVE', 'DORMANT', 'CLOSING', 'ARCHIVED')


def expected_code(capability, lifecycle_status, suspended):
    """Table de l'ADR 0011 §4.2 écrite indépendamment de l'implémentation (ordre : suspension, cycle de vie)."""
    if lifecycle_status == 'ERASED':
        return DENY_RELATION
    if suspended and capability not in SUSPENSION_ALLOWED:
        return DENY_SECURITY
    if lifecycle_status == 'CLOSING' and capability not in CLOSING_ALLOWED:
        return DENY_OBJECT_STATE
    if lifecycle_status == 'ARCHIVED' and capability not in ARCHIVED_ALLOWED:
        return DENY_OBJECT_STATE
    return None


class GateMatrixTests(SimpleTestCase):
    def test_every_capability_state_and_suspension_combination(self):
        for capability in capabilities.CAPABILITIES:
            for lifecycle_status in (*STATES, 'ERASED'):
                for suspended in (False, True):
                    measures = 'FULL_SUSPENSION' if suspended else ''
                    with self.subTest(capability=capability, lifecycle=lifecycle_status, suspended=suspended):
                        self.assertEqual(
                            capabilities.organization_gate(capability, lifecycle_status, measures),
                            expected_code(capability, lifecycle_status, suspended),
                        )

    def test_targeted_measures_never_change_the_gate(self):
        """Les mesures ciblées ne sont pas des refus d'état : leur contrôle vient après le rôle (B2)."""
        everything = ','.join(sorted(m for m in capabilities.MEASURES if m != 'FULL_SUSPENSION'))
        for capability in capabilities.CAPABILITIES:
            self.assertIsNone(capabilities.organization_gate(capability, 'ACTIVE', everything))

    def test_contract_examples(self):
        gate = capabilities.organization_gate
        self.assertEqual(gate('org.view_internal', 'CLOSING', 'FULL_SUSPENSION'), DENY_SECURITY)
        self.assertIsNone(gate('org.view_internal', 'CLOSING', ''))
        self.assertEqual(gate('org.view_internal', 'ARCHIVED', ''), DENY_OBJECT_STATE)
        self.assertEqual(gate('org.view_internal', 'ACTIVE', 'FULL_SUSPENSION'), DENY_SECURITY)
        self.assertIsNone(gate('org.leave', 'ARCHIVED', 'FULL_SUSPENSION'))
        self.assertIsNone(gate('offer.publish', 'DORMANT', ''))
        self.assertEqual(gate('org.leave', 'ERASED', ''), DENY_RELATION)

    def test_unknown_inputs_are_programming_errors(self):
        with self.assertRaises(capabilities.UnknownCapability):
            capabilities.organization_gate('org.inconnue', 'ACTIVE', '')
        with self.assertRaises(ValueError):
            capabilities.organization_gate('org.leave', 'INCONNU', '')
        with self.assertRaises(capabilities.UnknownMeasure):
            capabilities.organization_gate('org.leave', 'ACTIVE', 'MESURE_INCONNUE')

    def test_every_capability_is_classified_against_the_targeted_measures(self):
        blocked = set().union(*capabilities.MEASURE_BLOCKED_CAPABILITIES.values())
        classified = blocked | capabilities.UNRESTRICTABLE_CAPABILITIES
        self.assertEqual(set(capabilities.CAPABILITIES), classified)
        self.assertFalse(blocked & capabilities.UNRESTRICTABLE_CAPABILITIES)
        self.assertEqual(set(capabilities.MEASURE_BLOCKED_CAPABILITIES), set(capabilities.MEASURES))
        # Réduire l'exposition reste toujours permis (ADR 0011 §4.2).
        self.assertIn('offer.delete', capabilities.UNRESTRICTABLE_CAPABILITIES)
        self.assertIn('event.cancel', capabilities.UNRESTRICTABLE_CAPABILITIES)
        self.assertIn('event.delete', capabilities.UNRESTRICTABLE_CAPABILITIES)
        self.assertIn('event.check_in', capabilities.UNRESTRICTABLE_CAPABILITIES)  # billets déjà émis
        self.assertIn('org.leave', capabilities.UNRESTRICTABLE_CAPABILITIES)

    def test_exercisable_and_restricted_capabilities_are_disjoint_and_complete(self):
        org_scope = ('ORGANIZATION', None)
        for role in capabilities.ROLES:
            granted = set(capabilities.capabilities_for_role(role))
            for measures in ('', 'PUBLICATION_BLOCK', 'PUBLICATION_BLOCK,TEAM_CHANGES_BLOCK,PROFILE_EDIT_BLOCK'):
                restricted = set(capabilities.restricted_capabilities(role, org_scope, measures))
                exercisable = set(capabilities.exercisable_capabilities(role, org_scope, 'ACTIVE', measures))
                with self.subTest(role=role, measures=measures):
                    self.assertFalse(restricted & exercisable)
                    self.assertEqual(restricted | exercisable, granted)
                    self.assertTrue(restricted <= granted)
        self.assertEqual(
            capabilities.restricted_capabilities(EDITOR, org_scope, 'PUBLICATION_BLOCK'),
            ['event.edit', 'event.publish', 'job.edit', 'job.publish', 'job.withdraw', 'offer.edit', 'offer.publish'],
        )
        self.assertEqual(capabilities.restricted_capabilities(ANALYST, org_scope, 'PUBLICATION_BLOCK'), [])

    def test_suspension_and_lifecycle_are_not_restricted_capabilities(self):
        self.assertEqual(capabilities.restricted_capabilities(OWNER, ('ORGANIZATION', None), 'FULL_SUSPENSION'), [])
        self.assertEqual(
            capabilities.exercisable_capabilities(ANALYST, ('ORGANIZATION', None), 'ACTIVE', 'FULL_SUSPENSION'),
            ['org.leave'],
        )
        self.assertEqual(
            capabilities.exercisable_capabilities(OWNER, ('ORGANIZATION', None), 'CLOSING', ''),
            ['campaign.view_internal', 'event.view_internal', 'job.view_internal', 'offer.view_internal', 'org.archive',
             'org.leave', 'org.view_internal', 'org.view_restrictions', 'stats.view'],
        )

    def test_summary_helpers(self):
        self.assertEqual(capabilities.parse_measures(''), frozenset())
        self.assertEqual(capabilities.format_measures(['PUBLICATION_BLOCK', 'FULL_SUSPENSION']),
                         'FULL_SUSPENSION,PUBLICATION_BLOCK')


class StateBase(TeamTestBase):
    def put(self, state, suspended):
        lift_all(self.org)
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ACTIVE', closure_effective_at=None)
        self.org.refresh_from_db()
        if suspended:
            make_suspended(self.org)
        {'ACTIVE': lambda o: o, 'DORMANT': make_dormant, 'CLOSING': make_closing, 'ARCHIVED': make_archived}[state](
            self.org)
        self.org.refresh_from_db()

    def code_of(self, user, capability):
        try:
            services.authorize_on(user, CONTEXT_ORGANIZATION, self.org.pk, capability)
        except ContextDenied as exc:
            return exc.get_codes()
        return None


class AuthorizationMatrixTests(StateBase):
    def test_owner_for_every_state_suspension_and_capability(self):
        for state in STATES:
            for suspended in (False, True):
                self.put(state, suspended)
                for capability in capabilities.CAPABILITIES:
                    with self.subTest(state=state, suspended=suspended, capability=capability):
                        self.assertEqual(self.code_of(self.owner, capability), expected_code(capability, state, suspended))
                        self.assertEqual(
                            services.can(self.owner.pk, CONTEXT_ORGANIZATION, self.org.pk, capability),
                            expected_code(capability, state, suspended) is None,
                        )

    def test_state_is_checked_before_the_role_and_the_role_before_everything_else(self):
        self.assertEqual(self.code_of(self.analyst, 'offer.publish'), DENY_PERMISSION)
        self.put('ACTIVE', True)
        self.assertEqual(self.code_of(self.analyst, 'offer.publish'), DENY_SECURITY)
        self.put('ARCHIVED', False)
        self.assertEqual(self.code_of(self.analyst, 'offer.publish'), DENY_OBJECT_STATE)
        self.assertEqual(self.code_of(self.analyst, 'org.leave'), None)
        self.assertEqual(self.code_of(self.outsider, 'org.leave'), DENY_RELATION)  # non-membre d'abord

    def test_restricted_account_only_keeps_leave(self):
        Sanction.objects.create(user=self.editor, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        for state, suspended in (('ACTIVE', False), ('DORMANT', False), ('ACTIVE', True), ('CLOSING', False)):
            self.put(state, suspended)
            for capability in ('offer.publish', 'org.view_internal', 'offer.view_internal', 'org.leave'):
                with self.subTest(state=state, suspended=suspended, capability=capability):
                    code = self.code_of(self.editor, capability)
                    if capability == 'org.leave':
                        self.assertIsNone(code)
                    else:
                        self.assertIn(code, (DENY_SECURITY, DENY_OBJECT_STATE))
        self.put('ACTIVE', False)
        self.assertEqual(self.code_of(self.editor, 'offer.publish'), DENY_SECURITY)

    def test_erased_organization_is_not_reachable_by_a_member(self):
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ERASED')
        for capability in ('org.leave', 'org.view_internal'):
            self.assertEqual(self.code_of(self.owner, capability), DENY_RELATION)
        self.assertEqual(services.get_unavailable_organizations(self.owner), [])
        self.assertEqual([c.type for c in services.get_contexts_for_user(self.owner)], ['USER'])

    def test_organization_routes_follow_the_same_gate(self):
        client = APIClient()
        client.force_authenticate(self.owner)
        url = f'{ORGS}{self.org.pk}/'
        self.put('ACTIVE', True)
        self.assertEqual(client.get(url + 'internal/').json()['code'], DENY_SECURITY)
        self.put('CLOSING', False)
        self.assertEqual(client.get(url + 'internal/').status_code, 200)  # org.view_internal permise en fermeture
        self.assertEqual(client.patch(url, {'description': 'x y z'}, format='json').json()['code'], DENY_OBJECT_STATE)
        self.put('CLOSING', True)
        self.assertEqual(client.get(url + 'internal/').json()['code'], DENY_SECURITY)  # suspension d'abord
        self.assertEqual(client.post(url + 'leave/').status_code, 409)  # dernier administrateur principal
        self.put('ARCHIVED', False)
        self.assertEqual(client.get(url + 'internal/').json()['code'], DENY_OBJECT_STATE)


class ContextsContractTests(StateBase):
    def contexts(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client.get(CONTEXTS).json()

    def test_dormant_organization_stays_a_context_and_results_carry_the_new_keys(self):
        make_dormant(self.org)
        body = self.contexts(self.editor)
        item = next(r for r in body['results'] if r['type'] == 'ORGANIZATION')
        self.assertEqual(
            (item['lifecycle_status'], item['restrictions'], item['restricted_capabilities'], item['status']),
            ('DORMANT', {'suspended': False, 'measures': []}, [], 'ACTIVE'),
        )
        self.assertEqual(body['unavailable'], [])

    def test_targeted_measure_keeps_the_context_and_splits_capabilities(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        item = next(r for r in self.contexts(self.editor)['results'] if r['type'] == 'ORGANIZATION')
        self.assertEqual(item['restrictions'], {'suspended': False, 'measures': ['PUBLICATION_BLOCK']})
        self.assertEqual(
            item['restricted_capabilities'],
            ['event.edit', 'event.publish', 'job.edit', 'job.publish', 'job.withdraw', 'offer.edit', 'offer.publish'])
        self.assertNotIn('offer.publish', item['capabilities'])
        self.assertIn('offer.delete', item['capabilities'])
        self.assertFalse(set(item['capabilities']) & set(item['restricted_capabilities']))

    def test_unavailable_has_exactly_twelve_keys_and_origin_only_for_administrators(self):
        make_archived(self.org)
        keys = {
            'type', 'id', 'name', 'role', 'org_type', 'photo', 'migrated_from_business', 'status', 'lifecycle_status',
            'restrictions', 'lifecycle_origin', 'capabilities',
        }
        for user, origin, caps in (
            (self.owner, 'CONNECTE_PLUS', ['org.leave', 'org.view_restrictions']),
            (self.admin, 'CONNECTE_PLUS', ['org.leave', 'org.view_restrictions']),
            (self.editor, None, ['org.leave']),
            (self.analyst, None, ['org.leave']),
        ):
            item = self.contexts(user)['unavailable'][0]
            with self.subTest(user=user.email):
                self.assertEqual(set(item), keys)
                self.assertEqual((item['lifecycle_origin'], item['capabilities'], item['status']), (origin, caps, 'ARCHIVED'))

    def test_closing_and_suspended_organization_lists(self):
        make_closing(self.org)
        item = self.contexts(self.owner)['unavailable'][0]
        self.assertEqual(
            item['capabilities'],
            ['campaign.view_internal', 'event.view_internal', 'job.view_internal', 'offer.view_internal', 'org.archive',
             'org.leave', 'org.view_internal', 'org.view_restrictions', 'stats.view'],
        )
        self.assertEqual((item['lifecycle_status'], item['status']), ('CLOSING', 'ARCHIVED'))
        make_suspended(self.org)
        item = self.contexts(self.owner)['unavailable'][0]
        self.assertEqual(item['capabilities'], ['org.archive', 'org.leave', 'org.view_restrictions'])
        self.assertEqual(item['restrictions'], {'suspended': True, 'measures': ['FULL_SUSPENSION']})

    def test_number_of_queries_is_unchanged(self):
        make_suspended(new_org(name='Autre', org_type='ONG'))  # une organisation sans lien
        for index in range(3):
            other = new_org(name=f'S{index}', org_type='ONG')
            Membership.objects.create(organization=other, user=self.owner, role=OWNER)
            (make_suspended if index % 2 else make_archived)(other)
        client = APIClient()
        client.force_authenticate(self.owner)
        with self.assertNumQueries(3):
            client.get(CONTEXTS)


class InternalContractTests(StateBase):
    def internal(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client.get(f'{ORGS}{self.org.pk}/internal/')

    def test_new_keys_derived_status_and_origin(self):
        body = self.internal(self.owner).json()
        self.assertEqual(body['status'], 'ACTIVE')
        self.assertEqual(body['restrictions'], {'suspended': False, 'measures': []})
        self.assertEqual(body['restricted_capabilities'], [])
        self.assertIs(body['name_locked'], False)
        self.assertEqual(set(body['lifecycle']), {'status', 'since', 'closure_effective_at', 'origin'})
        self.assertEqual((body['lifecycle']['status'], body['lifecycle']['origin']), ('ACTIVE', None))

    def test_closing_is_readable_with_the_derived_status_and_origin_for_administrators(self):
        make_closing(self.org)
        for user, origin in ((self.owner, 'MEMBERS'), (self.admin, 'MEMBERS'), (self.editor, None), (self.analyst, None)):
            body = self.internal(user).json()
            with self.subTest(user=user.email):
                self.assertEqual((body['lifecycle']['status'], body['lifecycle']['origin']), ('CLOSING', origin))
                self.assertEqual(body['status'], 'ARCHIVED')

    def test_name_locked_follows_the_verification_pieces(self):
        from .models import KycDocument

        KycDocument.objects.create(
            organization=self.org, document_type='RCCM', status=KycDocument.STATUS_EN_ATTENTE,
        )
        self.assertIs(self.internal(self.owner).json()['name_locked'], True)


class PublicVisibilityTests(StateBase):
    """Chaque lecture publique ou interne passe par la garde : on n'écrit QUE les colonnes dénormalisées."""

    def flags(self):
        return services.get_seller_context_public_flags([(CONTEXT_ORGANIZATION, self.org.pk)])[
            (CONTEXT_ORGANIZATION, self.org.pk)]

    def listed(self):
        queryset = services.public_organizations_queryset({})
        return queryset.filter(pk=self.org.pk).exists()

    def test_public_flags_and_directory_by_state(self):
        expectations = {
            ('ACTIVE', False): (True, True), ('DORMANT', False): (True, False), ('CLOSING', False): (False, False),
            ('ARCHIVED', False): (False, False), ('ACTIVE', True): (False, False), ('DORMANT', True): (False, False),
        }
        for (state, suspended), (public, listed) in expectations.items():
            self.put(state, suspended)
            with self.subTest(state=state, suspended=suspended):
                self.assertEqual((self.flags(), self.listed()), (public, listed))
                self.assertEqual(services.is_seller_context_public(CONTEXT_ORGANIZATION, self.org.pk), public)

    def test_visibility_hiding_measure_hides_but_a_targeted_one_does_not(self):
        make_suspended(self.org, measure='PUBLIC_VISIBILITY_HIDDEN')
        self.org.refresh_from_db()
        self.assertTrue(self.org.public_visibility_blocked)
        self.assertEqual((self.flags(), self.listed()), (False, False))
        lift_all(self.org)
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        self.org.refresh_from_db()
        self.assertFalse(self.org.public_visibility_blocked)
        self.assertEqual((self.flags(), self.listed()), (True, True))

    def test_every_reader_follows_the_state(self):
        readers = {
            'roles': lambda: (CONTEXT_ORGANIZATION, self.org.pk) in services.get_user_context_roles(self.editor.pk),
            'recipients': lambda: bool(services.get_context_recipients(CONTEXT_ORGANIZATION, self.org.pk, 'offer.edit')),
            'accessible': lambda: self.org.pk in services.get_accessible_organization_ids(self.editor.pk, 'offer.edit'),
            'capable': lambda: (CONTEXT_ORGANIZATION, self.org.pk) in services.get_capable_contexts(
                self.editor.pk, 'offer.edit'),
            'acts': lambda: services.acts_for_context(self.editor.pk, CONTEXT_ORGANIZATION, self.org.pk),
            'channels': lambda: bool(services.get_context_allowed_channels(
                [(CONTEXT_ORGANIZATION, self.org.pk)])[(CONTEXT_ORGANIZATION, self.org.pk)]),
            'contexts': lambda: any(c.id == self.org.pk for c in services.get_contexts_for_user(self.editor)),
            'unavailable': lambda: any(c.id == self.org.pk for c in services.get_unavailable_organizations(self.editor)),
            'operational': lambda: services.is_organization_operational(Organization.objects.get(pk=self.org.pk)),
        }
        # (état, suspendue) -> lecteurs vrais
        for state, suspended in (('ACTIVE', False), ('DORMANT', False), ('CLOSING', False), ('ARCHIVED', False),
                                 ('ACTIVE', True)):
            self.put(state, suspended)
            operational = state in ('ACTIVE', 'DORMANT') and not suspended
            for name, reader in readers.items():
                if name in ('roles', 'recipients', 'accessible', 'capable', 'channels', 'contexts', 'operational'):
                    expected = operational
                elif name == 'unavailable':
                    expected = not operational
                else:  # `acts` : suspendue seulement exclue (comportement documenté)
                    expected = not suspended
                with self.subTest(state=state, suspended=suspended, reader=name):
                    self.assertEqual(bool(reader()), expected)

    def test_contact_guard(self):
        self.put('ACTIVE', False)
        services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk)
        self.put('DORMANT', False)
        services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk)
        for state, suspended, code in (
            ('ACTIVE', True, DENY_SECURITY), ('CLOSING', False, DENY_OBJECT_STATE), ('ARCHIVED', False, DENY_OBJECT_STATE),
            ('ARCHIVED', True, DENY_SECURITY),
        ):
            self.put(state, suspended)
            with self.subTest(state=state, suspended=suspended):
                with self.assertRaises(ContextDenied) as caught:
                    services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk)
                self.assertEqual(caught.exception.get_codes(), code)

    def test_membership_count_ignores_state(self):
        from .organizations import count_active_memberships

        base = count_active_memberships(self.editor.pk)
        make_archived(self.org)
        make_suspended(self.org)
        self.assertEqual(count_active_memberships(self.editor.pk), base)  # ni l'archivage ni la suspension ne libèrent


class StaffSuspensionTests(StateBase):
    def staff(self):
        from django.contrib.auth.models import Permission

        from .tests_organizations import make_user

        from .models import User

        user = User.objects.filter(email='staffeur@example.com').first() or make_user('staffeur', is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(
            codename__in=['impose_organizationrestriction', 'lift_organizationrestriction']))
        return type(user).objects.get(pk=user.pk)

    def test_impose_sets_summary_audit_and_visibility_event_once(self):
        staff = self.staff()
        first = services.impose_restriction(
            staff, self.org.pk, 'FULL_SUSPENSION', 'verification_identity', communicated_reason='Pièces incohérentes',
            disclosure='STANDARD', internal_note='NOTE-INTERNE-ZZ',
        )
        self.org.refresh_from_db()
        self.assertEqual((self.org.active_restriction_measures, self.org.public_visibility_blocked), ('FULL_SUSPENSION', True))
        self.assertEqual(first.required_action, 'CONTACT_SUPPORT')
        second = services.impose_restriction(staff, self.org.pk, 'FULL_SUSPENSION', 'other')
        events = list(OutboxEvent.objects.filter(event_type='identity.seller_context_status_changed'))
        self.assertEqual([e.payload['reason'] for e in events], ['suspended'])  # seconde pose : visibilité inchangée
        services.lift_restriction(staff, first.pk, 'issued_in_error')
        self.assertEqual(OutboxEvent.objects.filter(event_type='identity.seller_context_status_changed').count(), 1)
        services.lift_restriction(staff, second.pk, 'resolved')
        reasons = [e.payload['reason'] for e in OutboxEvent.objects.filter(
            event_type='identity.seller_context_status_changed').order_by('created_at')]
        self.assertEqual(reasons, ['suspended', 'reactivated'])
        self.org.refresh_from_db()
        self.assertEqual((self.org.active_restriction_measures, self.org.public_visibility_blocked), ('', False))
        actions = list(AuditLog.objects.filter(action__startswith='ORG_RESTRICTION').order_by('created_at').values_list(
            'action', flat=True))
        self.assertEqual(actions, ['ORG_RESTRICTION_IMPOSED'] * 2 + ['ORG_RESTRICTION_LIFTED'] * 2)

    def test_default_required_action_falls_back_when_the_category_proposes_an_incompatible_one(self):
        from .models import RestrictionCategory

        RestrictionCategory.objects.filter(code='other').update(default_required_action='SUBMIT_DOCUMENTS')
        restriction = services.impose_restriction(self.staff(), self.org.pk, 'FULL_SUSPENSION', 'other')
        self.assertEqual(restriction.required_action, 'CONTACT_SUPPORT')

    def test_retired_category_and_past_end_date_are_refused(self):
        from rest_framework.exceptions import ValidationError

        from .models import RestrictionCategory

        RestrictionCategory.objects.filter(code='other').update(is_active=False)
        with self.assertRaises(ValidationError):
            services.impose_restriction(self.staff(), self.org.pk, 'FULL_SUSPENSION', 'other')
        RestrictionCategory.objects.filter(code='other').update(is_active=True)
        with self.assertRaises(ValidationError):
            services.impose_restriction(
                self.staff(), self.org.pk, 'FULL_SUSPENSION', 'other', ends_at=timezone.now() - timedelta(days=1),
            )
        with self.assertRaises(ValidationError):
            services.impose_restriction(self.staff(), self.org.pk, 'FULL_SUSPENSION', 'other',
                                        communicated_reason='x' * 501)

    def test_unknown_organization_is_refused_without_oracle(self):
        import uuid

        with self.assertRaises(ContextDenied) as caught:
            services.impose_restriction(self.staff(), uuid.uuid4(), 'FULL_SUSPENSION', 'other')
        self.assertEqual(caught.exception.get_codes(), DENY_RELATION)

    def test_member_cannot_lift_and_staff_flag_alone_opens_nothing(self):
        make_suspended(self.org)
        restriction = OrganizationRestriction.objects.get(organization=self.org)
        for user in (self.owner, self.admin):
            with self.assertRaises(ContextDenied):
                services.lift_restriction(user, restriction.pk, 'resolved')
        superuser_like = self.owner
        superuser_like.is_staff = True
        with self.assertRaises(ContextDenied):
            services.lift_restriction(superuser_like, restriction.pk, 'resolved')

    def test_expiry_command_expires_due_restrictions_and_republishes_visibility(self):
        staff = self.staff()
        restriction = services.impose_restriction(
            staff, self.org.pk, 'FULL_SUSPENSION', 'other', ends_at=timezone.now() + timedelta(days=1),
        )
        call_command('sync_organization_restrictions', verbosity=0)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'FULL_SUSPENSION')  # pas encore échue
        OrganizationRestriction.objects.filter(pk=restriction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        call_command('sync_organization_restrictions', verbosity=0)
        call_command('sync_organization_restrictions', verbosity=0)  # idempotente
        restriction.refresh_from_db()
        self.org.refresh_from_db()
        self.assertEqual((restriction.status, restriction.lift_reason), ('EXPIRED', 'expired'))
        self.assertEqual((self.org.active_restriction_measures, self.org.public_visibility_blocked), ('', False))
        self.assertEqual(AuditLog.objects.filter(action='ORG_RESTRICTION_EXPIRED', actor=None).count(), 1)
        self.assertEqual(
            [e.payload['reason'] for e in OutboxEvent.objects.filter(
                event_type='identity.seller_context_status_changed').order_by('created_at')],
            ['suspended', 'reactivated'],
        )

    def test_sync_repairs_a_stale_summary(self):
        make_suspended(self.org)
        Organization.objects.filter(pk=self.org.pk).update(active_restriction_measures='', public_visibility_blocked=False)
        self.assertEqual(services.sync_restriction_summaries(), 1)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'FULL_SUSPENSION')
        self.assertEqual(services.sync_restriction_summaries(), 0)

    def test_archive_records_the_transition_and_keeps_axes_independent(self):
        archive_as_member(self.owner, self.org.pk)
        # Fermeture sans délai : `ACTIVE -> CLOSING -> ARCHIVED` dans la même transaction (ADR 0011 D7).
        transition = OrganizationLifecycleTransition.objects.get(organization=self.org, to_status='ARCHIVED')
        self.assertEqual(
            (transition.from_status, transition.to_status, transition.reason, transition.actor_id),
            ('CLOSING', 'ARCHIVED', 'member_closure', self.owner.pk),
        )
        self.org.refresh_from_db()
        self.assertEqual(lifecycle.lifecycle_origin(self.org.lifecycle_reason), 'MEMBERS')
        with self.assertRaises(Exception):
            lifecycle.change_lifecycle(self.org, 'DORMANT', 'dormancy')  # ARCHIVED -> DORMANT : hors machine d'états


class NoLeakTests(StateBase):
    SENTINELS = ('NOTE-INTERNE-SENTINELLE', 'MOTIF-COMMUNIQUE-SENTINELLE')

    def test_internal_note_reason_and_author_never_leave_the_domain_in_b1(self):
        from django.contrib.auth.models import Permission

        from .tests_organizations import make_user

        staff = make_user('staff-secret', is_staff=True)
        staff.full_name = 'Nom Secret Du Personnel'
        staff.save()
        staff.user_permissions.add(*Permission.objects.filter(
            codename__in=['impose_organizationrestriction', 'lift_organizationrestriction']))
        staff = type(staff).objects.get(pk=staff.pk)
        restriction = services.impose_restriction(
            staff, self.org.pk, 'FULL_SUSPENSION', 'verification_identity', communicated_reason=self.SENTINELS[1],
            internal_note=self.SENTINELS[0],
        )
        audit_blobs = [a.details for a in AuditLog.objects.all()] + [json.dumps(e.payload) for e in OutboxEvent.objects.all()]
        blobs = []
        client = APIClient()
        for user in (self.owner, self.admin, self.editor, self.analyst):
            client.force_authenticate(user)
            blobs.append(client.get(CONTEXTS).content.decode())
            blobs.append(client.get(f'{ORGS}{self.org.pk}/internal/').content.decode())
        client.force_authenticate(self.outsider)
        blobs.append(client.get(CONTEXTS).content.decode())
        blobs.append(client.get(ORGS).content.decode())
        from apps.notifications.models import Notification

        blobs += [f'{n.title} {n.content}' for n in Notification.objects.all()]
        for blob in audit_blobs + blobs:
            for secret in (*self.SENTINELS, 'Nom Secret Du Personnel', staff.email):
                self.assertNotIn(secret, blob)
        for blob in blobs:  # jamais l'auteur de la décision dans une réponse ou une notification
            self.assertNotIn(str(staff.pk), blob)
        # La catégorie (code ou libellé) n'est servie ni aux membres ordinaires ni aux tiers (détail : L1-19-B2).
        for blob in blobs:
            for secret in ('verification_identity', 'Vérification et identité', str(restriction.pk)):
                self.assertNotIn(secret, blob)

    def test_a_converted_style_restriction_is_limited_and_reveals_no_third_party_sanction(self):
        """Une suspension reprise de l'ancien statut est `LIMITED` + `other` : aucun motif, aucune sanction d'un tiers."""
        Sanction.objects.create(user=self.owner, sanction_type='SUSPENSION_TEMPORAIRE', reason='SANCTION-TIERS-SECRETE')
        make_suspended(self.org)
        restriction = OrganizationRestriction.objects.get(organization=self.org)
        self.assertEqual((restriction.disclosure, restriction.category.code, restriction.communicated_reason),
                         ('LIMITED', 'other', ''))
        client = APIClient()
        client.force_authenticate(self.admin)
        for url in (CONTEXTS, ORGS):
            self.assertNotIn('SANCTION-TIERS-SECRETE', client.get(url).content.decode())


class ForgottenReaderGuardTests(SimpleTestCase):
    """Recherche statique : l'ancien statut unique ne réapparaît nulle part hors migrations (ADR 0011 §12)."""

    FORBIDDEN = (
        r'Organization\.STATUS_', r'organization__status', r'suspension_reason\b', r'\bsuspend_organization\b',
        r'\breactivate_organization\b', r'allow_inactive', r'allow_archived', r'_check_organization_status',
    )
    # Fichiers qui nomment légitimement l'ancien état : migrations, test de conversion historique, ce fichier.
    ALLOWED_PARTS = ('migrations', 'tests_legacy_conversion.py', 'tests_lifecycle_restrictions.py', 'legacy_conversion.py')

    def test_old_status_never_reappears_outside_migrations(self):
        root = Path(__file__).resolve().parents[1]
        offenders = []
        for path in root.rglob('*.py'):
            if any(part in str(path) for part in self.ALLOWED_PARTS):
                continue
            text = path.read_text(encoding='utf-8')
            for pattern in self.FORBIDDEN:
                for match in re.finditer(pattern, text):
                    line = text.count('\n', 0, match.start()) + 1
                    offenders.append(f'{path.relative_to(root)}:{line}: {pattern}')
        self.assertEqual(offenders, [])

    def test_organization_model_has_no_status_field(self):
        names = {field.name for field in Organization._meta.get_fields()}
        self.assertFalse({'status', 'suspension_reason'} & names)
        self.assertTrue({'lifecycle_status', 'active_restriction_measures', 'public_visibility_blocked'} <= names)

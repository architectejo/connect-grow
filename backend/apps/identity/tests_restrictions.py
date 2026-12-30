"""L1-19-B2 : restrictions ciblées d'organisation (ADR 0011 §4.2, §4.4, §5.2, §6.1, §6.2, §8 ; contrat L1-17 §0, §2, §5).

- matrice mesure x capacité x rôle (table écrite indépendamment de l'implémentation) : effet et refus `DENY_RESTRICTION` ;
- refus par les routes : corps exact, réservé aux membres qui détiennent la capacité ;
- route `restrictions/` : rôles, clés exactes, divulgation limitée, historique, pagination, aucune fuite ;
- pose, modification, levée, expiration : audit sans donnée personnelle, événements, résumé, conflit d'intérêts ;
- restrictions système (liste fermée), entrées d'un acheteur (`kind`), lecteurs par lot.
"""
import json
from datetime import timedelta

from django.core.management import call_command
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.common.contexts import (
    CONTEXT_ORGANIZATION, DENY_PERMISSION, DENY_RELATION, DENY_RESTRICTION, DENY_SECURITY, ContextDenied,
)
from apps.common.exception_handler import CodedAPIException
from apps.moderation.models import AuditLog, Sanction
from apps.platform_core.models import OutboxEvent

from . import capabilities, restrictions, services
from .models import Membership, Organization, OrganizationRestriction, RestrictionCategory
from .testing import lift_all, make_archived, make_closing, make_suspended
from .tests_organizations import ADMIN, ANALYST, EDITOR, OWNER, TeamTestBase, make_user

ORGS = '/api/v1/accounts/organizations/'

# Table de l'ADR 0011 §4.2, complétée par ses §18 (`event.*`) et §19 (`job.*`, `campaign.*`) : capacités retirées aux
# MEMBRES par chaque mesure ciblée.
BLOCKED = {
    'PUBLICATION_BLOCK': {
        'offer.publish', 'offer.edit', 'event.publish', 'event.edit', 'job.publish', 'job.edit', 'job.withdraw',
    },
    'PUBLIC_VISIBILITY_HIDDEN': set(),
    'CONTACT_BLOCK': set(),
    'MESSAGING_BLOCK': {'message.reply'},
    'REVIEW_REPLY_BLOCK': {'review.reply'},
    'TEAM_CHANGES_BLOCK': {'org.manage_members', 'org.manage_roles', 'event.manage_staff'},
    'PROFILE_EDIT_BLOCK': {
        'org.edit_profile', 'campaign.publish', 'campaign.edit', 'campaign.withdraw', 'campaign.view_donors',
    },
}
TARGETED = tuple(BLOCKED)
DENIAL_DETAIL = "Cette action est actuellement restreinte pour cette organisation."
RESTRICTION_KEYS = {
    'id', 'status', 'measure', 'scope', 'category', 'explanation', 'communicated_reason', 'disclosure', 'since',
    'ends_at', 'required_action', 'appeal', 'lifted_at',
}


class RestrictionBase(TeamTestBase):
    def setUp(self):
        super().setUp()
        self.staff = self.staff_user()
        self.users = {OWNER: self.owner, ADMIN: self.admin, EDITOR: self.editor, ANALYST: self.analyst}

    def impose(self, measure='PUBLICATION_BLOCK', category='other', **kwargs):
        return services.impose_restriction(self.staff, self.org.pk, measure, category, **kwargs)

    def code_and_measure(self, user, capability):
        try:
            services.authorize_on(user, CONTEXT_ORGANIZATION, self.org.pk, capability)
        except ContextDenied as exc:
            return exc.get_codes(), getattr(exc, 'measure', None)
        return None, None

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def events(self, event_type='identity.organization_restriction_changed'):
        return list(OutboxEvent.objects.filter(event_type=event_type).order_by('created_at'))


class MeasureMatrixTests(RestrictionBase):
    def test_the_table_of_the_code_is_the_adr_table(self):
        self.assertEqual(
            {m: set(c) for m, c in capabilities.MEASURE_BLOCKED_CAPABILITIES.items() if m != 'FULL_SUSPENSION'}, BLOCKED,
        )
        self.assertEqual(set(restrictions.IMPOSABLE_MEASURES), set(capabilities.MEASURES))

    def test_every_measure_role_and_capability(self):
        """Matrice mesure x rôle x capacité : le rôle d'abord (`DENY_PERMISSION`), puis la restriction ciblée."""
        for measure in TARGETED:
            lift_all(self.org)
            make_suspended(self.org, measure=measure)
            self.org.refresh_from_db()
            for role, user in self.users.items():
                for capability, holders in capabilities.CAPABILITIES.items():
                    if role not in holders:
                        expected = (DENY_PERMISSION, None)
                    elif capability in BLOCKED[measure]:
                        expected = (DENY_RESTRICTION, measure)
                    else:
                        expected = (None, None)
                    with self.subTest(measure=measure, role=role, capability=capability):
                        self.assertEqual(self.code_and_measure(user, capability), expected)
                        self.assertEqual(
                            services.can(user.pk, CONTEXT_ORGANIZATION, self.org.pk, capability), expected[0] is None,
                        )

    def test_a_non_member_never_learns_of_a_restriction(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        for capability in ('offer.publish', 'offer.edit', 'org.leave'):
            self.assertEqual(self.code_and_measure(self.outsider, capability), (DENY_RELATION, None))

    def test_state_and_account_are_checked_before_the_restriction(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        Sanction.objects.create(user=self.editor, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (DENY_SECURITY, None))
        make_archived(self.org)
        self.assertEqual(self.code_and_measure(self.owner, 'offer.publish')[0], 'DENY_OBJECT_STATE')

    def test_reducing_exposure_and_leaving_are_never_blocked(self):
        for measure in TARGETED:
            lift_all(self.org)
            make_suspended(self.org, measure=measure)
            with self.subTest(measure=measure):
                self.assertEqual(self.code_and_measure(self.editor, 'offer.delete'), (None, None))
                self.assertEqual(self.code_and_measure(self.editor, 'org.leave'), (None, None))
                self.assertEqual(self.code_and_measure(self.owner, 'org.view_restrictions'), (None, None))
                self.assertEqual(self.code_and_measure(self.owner, 'org.archive'), (None, None))

    def test_ignore_restrictions_is_explicit_and_only_skips_the_targeted_check(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        services.authorize_on(self.editor, CONTEXT_ORGANIZATION, self.org.pk, 'offer.edit', ignore_restrictions=True)
        self.assertTrue(services.can(
            self.editor.pk, CONTEXT_ORGANIZATION, self.org.pk, 'offer.edit', ignore_restrictions=True,
        ))
        self.assertFalse(services.can(self.editor.pk, CONTEXT_ORGANIZATION, self.org.pk, 'offer.edit'))
        with self.assertRaises(ContextDenied) as caught:  # le rôle reste contrôlé
            services.authorize_on(self.analyst, CONTEXT_ORGANIZATION, self.org.pk, 'offer.edit', ignore_restrictions=True)
        self.assertEqual(caught.exception.get_codes(), DENY_PERMISSION)

    def test_several_measures_each_block_their_own_capabilities(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        make_suspended(self.org, measure='REVIEW_REPLY_BLOCK')
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (DENY_RESTRICTION, 'PUBLICATION_BLOCK'))
        self.assertEqual(self.code_and_measure(self.editor, 'review.reply'), (DENY_RESTRICTION, 'REVIEW_REPLY_BLOCK'))
        self.assertEqual(self.code_and_measure(self.editor, 'offer.delete'), (None, None))

    def test_deny_restriction_always_carries_a_measure_and_nothing_else_does(self):
        with self.assertRaises(ValueError):
            ContextDenied(DENY_RESTRICTION)
        with self.assertRaises(ValueError):
            ContextDenied(DENY_PERMISSION, measure='PUBLICATION_BLOCK')


class RouteRefusalTests(RestrictionBase):
    def test_a_member_with_the_capability_receives_the_exact_contract_body(self):
        make_suspended(self.org, measure='PROFILE_EDIT_BLOCK')
        response = self.client_for(self.owner).patch(f'{ORGS}{self.org.pk}/', {'description': 'Nouveau texte long'}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json(), {'detail': DENIAL_DETAIL, 'code': 'DENY_RESTRICTION', 'measure': 'PROFILE_EDIT_BLOCK'},
        )

    def test_a_member_without_the_capability_receives_the_role_refusal_and_no_measure(self):
        make_suspended(self.org, measure='PROFILE_EDIT_BLOCK')
        response = self.client_for(self.editor).patch(f'{ORGS}{self.org.pk}/', {'description': 'Nouveau texte long'}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
        self.assertNotIn('measure', response.json())

    def test_a_non_member_receives_the_relation_refusal(self):
        make_suspended(self.org, measure='PROFILE_EDIT_BLOCK')
        response = self.client_for(self.outsider).patch(f'{ORGS}{self.org.pk}/', {'description': 'Nouveau texte long'}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_RELATION'))
        self.assertNotIn('measure', response.json())

    def test_profile_edit_block_does_not_block_other_actions(self):
        make_suspended(self.org, measure='PROFILE_EDIT_BLOCK')
        self.assertEqual(self.client_for(self.owner).get(f'{ORGS}{self.org.pk}/internal/').status_code, 200)
        self.assertEqual(self.client_for(self.owner).get(f'{ORGS}{self.org.pk}/members/').status_code, 200)

    def test_team_changes_block_refuses_every_team_operation_and_keeps_leave(self):
        make_suspended(self.org, measure='TEAM_CHANGES_BLOCK')
        extra = make_user('extra')
        membership = Membership.objects.get(organization=self.org, user=self.editor)
        calls = (
            lambda: services.add_member(self.owner, self.org.pk, extra.pk, EDITOR),
            lambda: services.create_invitation(self.owner, self.org.pk, EDITOR),
            lambda: services.change_member_role(self.owner, self.org.pk, self.editor.pk, ANALYST),
            lambda: services.change_role(self.owner, self.org.pk, membership.pk, ANALYST),
            lambda: services.revoke_member(self.owner, self.org.pk, self.editor.pk),
            lambda: services.remove_member(self.owner, self.org.pk, membership.pk),
        )
        for index, call in enumerate(calls):
            with self.subTest(call=index):
                self.assertDenied(DENY_RESTRICTION, call)
        self.assertEqual(Membership.objects.get(pk=membership.pk).role, EDITOR)
        services.leave_organization(self.analyst, self.org.pk)  # la sortie volontaire reste permise
        self.assertEqual(self.role_of(self.analyst), None)

    def test_team_route_returns_the_contract_body(self):
        make_suspended(self.org, measure='TEAM_CHANGES_BLOCK')
        membership = Membership.objects.get(organization=self.org, user=self.editor)
        response = self.client_for(self.owner).delete(f'{ORGS}{self.org.pk}/members/{membership.pk}/')
        self.assertEqual(
            (response.status_code, response.json()),
            (403, {'detail': DENIAL_DETAIL, 'code': 'DENY_RESTRICTION', 'measure': 'TEAM_CHANGES_BLOCK'}),
        )

    def test_lifting_the_restriction_restores_the_action(self):
        restriction = self.impose('PROFILE_EDIT_BLOCK')
        self.assertDenied(DENY_RESTRICTION, services.update_organization, self.owner, self.org.pk, description='Texte long ok')
        services.lift_restriction(self.staff, restriction.pk, 'resolved')
        services.update_organization(self.owner, self.org.pk, description='Texte long ok')


class RestrictionsRouteTests(RestrictionBase):
    def url(self, org=None):
        return f'{ORGS}{(org or self.org).pk}/restrictions/'

    def get(self, user, query='', org=None):
        return self.client_for(user).get(self.url(org) + query)

    def test_administrators_read_the_detail_with_the_exact_keys(self):
        self.impose(
            'PUBLICATION_BLOCK', 'publication_content', communicated_reason='Contenu à corriger',
            required_action_detail='Retirez les photos', internal_note='NOTE-INTERNE-SENTINELLE',
        )
        for user in (self.owner, self.admin):
            response = self.get(user)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Cache-Control'], 'private, no-store')
            body = response.json()
            self.assertEqual(set(body), {'count', 'next', 'previous', 'results'})
            self.assertEqual(body['count'], 1)
            item = body['results'][0]
            with self.subTest(user=user.email):
                self.assertEqual(set(item), RESTRICTION_KEYS)
                self.assertEqual(item['status'], 'ACTIVE')
                self.assertEqual(item['measure'], 'PUBLICATION_BLOCK')
                self.assertEqual(item['scope'], {'type': 'ORGANIZATION', 'id': None})
                self.assertEqual(item['category']['code'], 'publication_content')
                self.assertEqual(item['category']['label'], "Publication et contenu")
                self.assertEqual(item['communicated_reason'], 'Contenu à corriger')
                self.assertEqual(item['disclosure'], 'STANDARD')
                self.assertEqual(set(item['required_action']), {'code', 'detail'})
                self.assertEqual(item['required_action']['detail'], 'Retirez les photos')
                self.assertEqual(set(item['appeal']), {'mode', 'deadline'})
                self.assertEqual(item['appeal']['mode'], 'SUPPORT_REQUEST')
                self.assertIsNone(item['ends_at'])
                self.assertIsNone(item['lifted_at'])

    def test_other_roles_and_outsiders_get_no_detail(self):
        self.impose('PUBLICATION_BLOCK')
        for user, code in ((self.editor, DENY_PERMISSION), (self.analyst, DENY_PERMISSION), (self.outsider, DENY_RELATION)):
            response = self.get(user)
            with self.subTest(user=user.email):
                self.assertEqual((response.status_code, response.json()['code']), (403, code))
                self.assertNotIn('results', response.json())

    def test_unknown_organization_and_anonymous(self):
        import uuid

        response = self.client_for(self.owner).get(f'{ORGS}{uuid.uuid4()}/restrictions/')
        self.assertEqual((response.status_code, response.json()['code']), (403, DENY_RELATION))
        self.assertEqual(APIClient().get(self.url()).status_code, 401)

    def test_a_restricted_account_gets_the_security_refusal(self):
        Sanction.objects.create(user=self.admin, sanction_type='SUSPENSION_TEMPORAIRE', reason='x')
        response = self.get(self.admin)
        self.assertEqual((response.status_code, response.json()['code']), (403, DENY_SECURITY))

    def test_readable_under_suspension_closing_and_archiving(self):
        self.impose('FULL_SUSPENSION')
        self.assertEqual(self.get(self.owner).status_code, 200)
        lift_all(self.org)
        make_closing(self.org)
        self.assertEqual(self.get(self.admin).status_code, 200)
        make_archived(self.org)
        self.assertEqual(self.get(self.owner).status_code, 200)
        self.assertEqual(self.get(self.editor).json()['code'], DENY_PERMISSION)

    def test_limited_disclosure_hides_only_the_communicated_reason(self):
        self.impose('PUBLICATION_BLOCK', 'security_integrity', communicated_reason='MOTIF-COMMUNIQUE-SENTINELLE',
                    disclosure='LIMITED')
        item = self.get(self.owner).json()['results'][0]
        self.assertIsNone(item['communicated_reason'])
        self.assertEqual(item['category']['code'], 'security_integrity')
        self.assertTrue(item['explanation'] is not None)
        self.assertEqual(item['required_action']['code'], 'CONTACT_SUPPORT')
        self.assertNotIn('MOTIF-COMMUNIQUE-SENTINELLE', json.dumps(item))

    def test_history_filter_default_and_invalid_value(self):
        first = self.impose('PUBLICATION_BLOCK')
        self.impose('REVIEW_REPLY_BLOCK')
        services.lift_restriction(self.staff, first.pk, 'resolved')
        self.assertEqual([i['measure'] for i in self.get(self.owner).json()['results']], ['REVIEW_REPLY_BLOCK'])
        history = self.get(self.owner, '?history=true').json()['results']
        self.assertEqual([i['measure'] for i in history], ['REVIEW_REPLY_BLOCK', 'PUBLICATION_BLOCK'])  # effectives d'abord
        self.assertEqual([i['status'] for i in history], ['ACTIVE', 'LIFTED'])
        self.assertIsNotNone(history[1]['lifted_at'])
        self.assertEqual(len(self.get(self.owner, '?history=false').json()['results']), 1)
        response = self.get(self.owner, '?history=maybe')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['history'][0], "Valeur attendue : true ou false.")
        self.assertEqual(response.data['history'][0].code, 'invalid_filter')
        # Pas d'oracle : la validation du filtre vient APRÈS les contrôles d'accès.
        self.assertEqual(self.get(self.editor, '?history=maybe').status_code, 403)

    def test_a_due_restriction_is_presented_expired_before_the_cron_and_is_no_longer_effective_listing(self):
        restriction = self.impose('PUBLICATION_BLOCK', ends_at=timezone.now() + timedelta(days=1))
        OrganizationRestriction.objects.filter(pk=restriction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.get(self.owner).json()['count'], 0)
        item = self.get(self.owner, '?history=true').json()['results'][0]
        self.assertEqual(item['status'], 'EXPIRED')

    def test_ordering_and_pagination(self):
        for measure in ('PUBLICATION_BLOCK', 'REVIEW_REPLY_BLOCK', 'CONTACT_BLOCK'):
            self.impose(measure)
        page = self.get(self.owner, '?page_size=2').json()
        self.assertEqual((page['count'], len(page['results'])), (3, 2))
        self.assertIsNotNone(page['next'])
        since = [i['since'] for i in self.get(self.owner).json()['results']]
        self.assertEqual(since, sorted(since, reverse=True))

    def test_no_internal_data_ever_leaves_the_route(self):
        sentinels = ('NOTE-INTERNE-SENTINELLE', 'Nom Secret Du Personnel')
        self.staff.full_name = sentinels[1]
        self.staff.save()
        restriction = self.impose(
            'PUBLICATION_BLOCK', 'trust_fraud_impersonation', internal_note=sentinels[0], source_id=None,
        )
        services.lift_restriction(self.staff, restriction.pk, 'issued_in_error')
        self.impose('REVIEW_REPLY_BLOCK', internal_note=sentinels[0])
        blob = self.get(self.owner, '?history=true').content.decode()
        for forbidden in (*sentinels, str(self.staff.pk), self.staff.email, 'imposed_by', 'lifted_by', 'internal_note',
                          'source_type', 'source_id', 'lift_reason', 'issued_in_error', 'staff'):
            self.assertNotIn(forbidden, blob)

    def test_an_action_made_impossible_by_a_later_measure_is_served_as_contact_support(self):
        first = self.impose('PUBLICATION_BLOCK', required_action='UPDATE_PROFILE', required_action_detail='Texte du détail')
        self.assertEqual(self.get(self.owner).json()['results'][0]['required_action'],
                         {'code': 'UPDATE_PROFILE', 'detail': 'Texte du détail'})
        self.impose('PROFILE_EDIT_BLOCK')
        items = {i['measure']: i for i in self.get(self.owner).json()['results']}
        self.assertEqual(items['PUBLICATION_BLOCK']['required_action'], {'code': 'CONTACT_SUPPORT', 'detail': None})
        self.assertEqual(OrganizationRestriction.objects.get(pk=first.pk).required_action, 'UPDATE_PROFILE')  # stockée telle quelle

    def test_category_texts_are_configurable_in_the_database(self):
        RestrictionCategory.objects.filter(code='other').update(label='Libellé modifié', explanation='Explication modifiée')
        self.impose('PUBLICATION_BLOCK', 'other')
        item = self.get(self.owner).json()['results'][0]
        self.assertEqual((item['category'], item['explanation']),
                         ({'code': 'other', 'label': 'Libellé modifié'}, 'Explication modifiée'))
        RestrictionCategory.objects.filter(code='other').update(is_active=False)
        self.assertEqual(self.get(self.owner).json()['results'][0]['category']['code'], 'other')  # restriction passée lisible
        with self.assertRaises(ValidationError):
            self.impose('PUBLICATION_BLOCK', 'other')  # mais plus posable

    def test_contexts_and_internal_carry_the_measures_after_a_pose(self):
        self.impose('PUBLICATION_BLOCK')
        body = self.client_for(self.editor).get(f'{ORGS}{self.org.pk}/internal/').json()
        self.assertEqual(body['restrictions'], {'suspended': False, 'measures': ['PUBLICATION_BLOCK']})
        self.assertEqual(
            body['restricted_capabilities'],
            ['event.edit', 'event.publish', 'job.edit', 'job.publish', 'job.withdraw', 'offer.edit', 'offer.publish'])
        # Un membre ordinaire voit les mesures mais jamais la catégorie ni le motif (Q33, D4).
        self.assertNotIn('other', json.dumps(body['restrictions']))


class StaffServicesTests(RestrictionBase):
    def test_every_measure_can_be_imposed_with_summary_audit_and_event(self):
        for measure in capabilities.MEASURES:
            lift_all(self.org)
            restriction = self.impose(measure, 'other', communicated_reason='MOTIF-COMMUNIQUE-SENTINELLE',
                                      internal_note='NOTE-INTERNE-SENTINELLE')
            self.org.refresh_from_db()
            with self.subTest(measure=measure):
                self.assertEqual(self.org.active_restriction_measures, measure)
                self.assertEqual(
                    self.org.public_visibility_blocked, measure in ('FULL_SUSPENSION', 'PUBLIC_VISIBILITY_HIDDEN'),
                )
                self.assertEqual(restriction.status, 'ACTIVE')
        details = [a.details for a in AuditLog.objects.filter(action='ORG_RESTRICTION_IMPOSED')]
        self.assertEqual(len(details), len(capabilities.MEASURES))
        payloads = [json.dumps(e.payload) for e in self.events()]
        for blob in details + payloads:
            self.assertNotIn('SENTINELLE', blob)
            self.assertNotIn(self.org.name, blob)
            self.assertNotIn(self.staff.email, blob)

    def test_event_payload_has_exactly_the_documented_keys(self):
        restriction = self.impose('CONTACT_BLOCK', 'commercial_activity')
        event = self.events()[0]
        self.assertEqual(
            event.payload,
            {'organization_id': str(self.org.pk), 'restriction_id': str(restriction.pk), 'measure': 'CONTACT_BLOCK',
             'change': 'imposed', 'category_code': 'commercial_activity', 'actor_id': str(self.staff.pk),
             'suspension_event': False},
        )
        self.assertEqual(self.events('identity.seller_context_status_changed'), [])  # contact bloqué : visibilité inchangée

    def test_invalid_inputs_are_field_errors(self):
        cases = (
            ({'measure': 'INCONNUE'}, 'measure'),
            ({'category_code': 'inconnue'}, 'category'),
            ({'disclosure': 'X'}, 'disclosure'),
            ({'appeal_mode': 'X'}, 'appeal_mode'),
            ({'required_action': 'X'}, 'required_action'),
            ({'communicated_reason': 'x' * 501}, 'communicated_reason'),
            ({'required_action_detail': 'x' * 301}, 'required_action_detail'),
            ({'internal_note': 'x' * 2001}, 'internal_note'),
            ({'ends_at': timezone.now() - timedelta(days=1)}, 'ends_at'),
            ({'source_type': 'governance'}, 'source_type'),
            ({'source_type': 'legacy_status'}, 'source_type'),
        )
        for overrides, field in cases:
            params = {'measure': 'PUBLICATION_BLOCK', 'category_code': 'other', **overrides}
            with self.subTest(field=field, value=str(overrides)[:40]):
                with self.assertRaises(ValidationError) as caught:
                    services.impose_restriction(self.staff, self.org.pk, params.pop('measure'), params.pop('category_code'), **params)
                self.assertIn(field, caught.exception.detail)
        self.assertEqual(OrganizationRestriction.objects.count(), 0)

    def test_permissions_are_server_side_and_members_cannot_impose(self):
        for user in (self.owner, self.admin, self.outsider):
            with self.subTest(user=user.email):
                self.assertDenied(DENY_PERMISSION, services.impose_restriction, user, self.org.pk, 'PUBLICATION_BLOCK', 'other')
        flagged = make_user('flag', is_staff=True, is_superuser=False)
        self.assertDenied(DENY_PERMISSION, services.impose_restriction, flagged, self.org.pk, 'PUBLICATION_BLOCK', 'other')
        self.assertEqual(OrganizationRestriction.objects.count(), 0)

    def test_required_action_compatibility_matrix(self):
        incompatible = {
            'SUBMIT_DOCUMENTS': {'FULL_SUSPENSION'}, 'REMOVE_CONTENT': {'FULL_SUSPENSION'},
            'UPDATE_PROFILE': {'FULL_SUSPENSION', 'PROFILE_EDIT_BLOCK'},
        }
        for action in ('NONE', 'CONTACT_SUPPORT', 'SUBMIT_DOCUMENTS', 'REGULARIZE_GOVERNANCE', 'REMOVE_CONTENT',
                       'UPDATE_PROFILE', 'AWAIT_REVIEW'):
            for measure in capabilities.MEASURES:
                lift_all(self.org)
                with self.subTest(action=action, measure=measure):
                    if measure in incompatible.get(action, set()):
                        with self.assertRaises(ValidationError) as caught:
                            self.impose(measure, required_action=action)
                        error = caught.exception.detail['required_action'][0]
                        self.assertEqual((str(error), error.code), ("Action impossible sous cette mesure.", 'required_action_incompatible'))
                    else:
                        self.assertEqual(self.impose(measure, required_action=action).required_action, action)

    def test_compatibility_also_covers_the_other_effective_restrictions(self):
        self.impose('PROFILE_EDIT_BLOCK')
        with self.assertRaises(ValidationError) as caught:
            self.impose('PUBLICATION_BLOCK', required_action='UPDATE_PROFILE')
        self.assertEqual(caught.exception.detail['required_action'][0].code, 'required_action_incompatible')

    def test_a_category_never_proposes_an_incompatible_default_action(self):
        RestrictionCategory.objects.filter(code='other').update(default_required_action='REMOVE_CONTENT')
        self.assertEqual(self.impose('FULL_SUSPENSION').required_action, 'CONTACT_SUPPORT')
        lift_all(self.org)
        self.assertEqual(self.impose('PUBLICATION_BLOCK').required_action, 'REMOVE_CONTENT')

    def test_the_interest_conflict_blocks_pose_update_and_lift_and_is_traced(self):
        staff_member = make_user('staffmember', is_staff=True)
        from django.contrib.auth.models import Permission

        staff_member.user_permissions.add(*Permission.objects.filter(
            codename__in=['impose_organizationrestriction', 'lift_organizationrestriction']))
        staff_member = type(staff_member).objects.get(pk=staff_member.pk)
        Membership.objects.create(organization=self.org, user=staff_member, role=ANALYST, status=Membership.STATUS_REVOKED)
        restriction = self.impose('PUBLICATION_BLOCK')
        for call in (
            lambda: services.impose_restriction(staff_member, self.org.pk, 'CONTACT_BLOCK', 'other'),
            lambda: services.update_restriction_disclosure(staff_member, restriction.pk, communicated_reason='x'),
            lambda: services.lift_restriction(staff_member, restriction.pk, 'resolved'),
        ):
            with self.assertRaises(services.OrganizationError) as caught:
                call()
            self.assertEqual(caught.exception.get_codes(), 'interest_conflict')
        self.assertEqual(AuditLog.objects.filter(action='ORG_RESTRICTION_DENIED').count(), 3)
        self.assertEqual(OrganizationRestriction.objects.get(pk=restriction.pk).status, 'ACTIVE')

    def test_two_restrictions_of_the_same_measure_coexist_and_lifting_one_keeps_the_other(self):
        first, second = self.impose('PUBLICATION_BLOCK'), self.impose('PUBLICATION_BLOCK', 'security_integrity')
        services.lift_restriction(self.staff, first.pk, 'resolved')
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'PUBLICATION_BLOCK')
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (DENY_RESTRICTION, 'PUBLICATION_BLOCK'))
        services.lift_restriction(self.staff, second.pk, 'resolved')
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, '')
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (None, None))
        self.assertBusiness('invalid_status', services.lift_restriction, self.staff, second.pk, 'resolved')

    def test_lifting_is_audited_evented_and_never_by_a_member_or_a_plan(self):
        restriction = self.impose('REVIEW_REPLY_BLOCK')
        for user in (self.owner, self.admin):
            self.assertDenied(DENY_PERMISSION, services.lift_restriction, user, restriction.pk, 'resolved')
        services.lift_restriction(self.staff, restriction.pk, 'appeal_upheld')
        restriction.refresh_from_db()
        self.assertEqual((restriction.status, restriction.lift_reason, restriction.lifted_by), ('LIFTED', 'appeal_upheld', self.staff))
        audit = AuditLog.objects.get(action='ORG_RESTRICTION_LIFTED')
        self.assertEqual(audit.details, f'organization={self.org.pk}; measure=REVIEW_REPLY_BLOCK; reason=appeal_upheld')
        self.assertEqual([e.payload['change'] for e in self.events()], ['imposed', 'lifted'])
        with self.assertRaises(ValidationError):
            services.lift_restriction(self.staff, self.impose('CONTACT_BLOCK').pk, 'expired')  # réservé au cron

    def test_update_changes_the_communication_only(self):
        restriction = self.impose('PUBLICATION_BLOCK', communicated_reason='Avant', internal_note='NOTE-INTERNE-SENTINELLE')
        ends = timezone.now() + timedelta(days=5)
        updated = services.update_restriction_disclosure(
            self.staff, restriction.pk, communicated_reason='MOTIF-COMMUNIQUE-SENTINELLE', disclosure='LIMITED',
            required_action='REMOVE_CONTENT', required_action_detail='Détail', appeal_mode='NONE', ends_at=ends,
        )
        self.assertEqual(
            (updated.communicated_reason, updated.disclosure, updated.required_action, updated.appeal_mode, updated.ends_at),
            ('MOTIF-COMMUNIQUE-SENTINELLE', 'LIMITED', 'REMOVE_CONTENT', 'NONE', ends),
        )
        audit = AuditLog.objects.get(action='ORG_RESTRICTION_UPDATED')
        self.assertEqual(
            audit.details,
            f'organization={self.org.pk}; fields=appeal_mode,communicated_reason,disclosure,ends_at,'
            'required_action,required_action_detail',
        )
        self.assertNotIn('SENTINELLE', audit.details)
        self.assertEqual([e.payload['change'] for e in self.events()], ['imposed', 'updated'])
        self.assertNotIn('SENTINELLE', json.dumps(self.events()[1].payload))
        cleared = services.update_restriction_disclosure(self.staff, restriction.pk, ends_at=None)
        self.assertIsNone(cleared.ends_at)

    def test_update_refuses_what_never_changes_and_bad_values(self):
        restriction = self.impose('PUBLICATION_BLOCK')
        for field, value in (('measure', 'CONTACT_BLOCK'), ('category', 'other'), ('scope_type', 'UNIT'),
                             ('imposed_by', None), ('internal_note', 'x')):
            with self.subTest(field=field):
                with self.assertRaises(ValidationError) as caught:
                    services.update_restriction_disclosure(self.staff, restriction.pk, **{field: value})
                self.assertIn(field, caught.exception.detail)
        with self.assertRaises(ValidationError):
            services.update_restriction_disclosure(self.staff, restriction.pk)
        with self.assertRaises(ValidationError):
            services.update_restriction_disclosure(self.staff, restriction.pk, ends_at=timezone.now() - timedelta(days=1))
        with self.assertRaises(ValidationError):
            services.update_restriction_disclosure(self.staff, restriction.pk, communicated_reason='x' * 501)
        self.assertDenied(DENY_PERMISSION, services.update_restriction_disclosure, self.owner, restriction.pk, disclosure='LIMITED')
        self.assertEqual(OrganizationRestriction.objects.get(pk=restriction.pk).measure, 'PUBLICATION_BLOCK')

    def test_update_rechecks_the_required_action_and_refuses_a_closed_restriction(self):
        self.impose('PROFILE_EDIT_BLOCK')
        restriction = self.impose('PUBLICATION_BLOCK')
        with self.assertRaises(ValidationError) as caught:
            services.update_restriction_disclosure(self.staff, restriction.pk, required_action='UPDATE_PROFILE')
        self.assertEqual(caught.exception.detail['required_action'][0].code, 'required_action_incompatible')
        services.lift_restriction(self.staff, restriction.pk, 'resolved')
        self.assertBusiness('invalid_status', services.update_restriction_disclosure, self.staff, restriction.pk,
                            disclosure='LIMITED')

    def test_public_visibility_hidden_hides_the_seller_and_republishes_visibility(self):
        restriction = self.impose('PUBLIC_VISIBILITY_HIDDEN')
        flags = services.get_seller_context_public_flags([(CONTEXT_ORGANIZATION, self.org.pk)])
        self.assertFalse(flags[(CONTEXT_ORGANIZATION, self.org.pk)])
        self.assertEqual([e.payload['reason'] for e in self.events('identity.seller_context_status_changed')[-1:]], ['restricted'])
        self.assertFalse(self.events()[0].payload['suspension_event'])
        services.lift_restriction(self.staff, restriction.pk, 'resolved')
        flags = services.get_seller_context_public_flags([(CONTEXT_ORGANIZATION, self.org.pk)])
        self.assertTrue(flags[(CONTEXT_ORGANIZATION, self.org.pk)])
        self.assertEqual(
            [e.payload['reason'] for e in self.events('identity.seller_context_status_changed')[-1:]], ['restriction_lifted'],
        )

    def test_a_publication_block_changes_no_visibility(self):
        restriction = self.impose('PUBLICATION_BLOCK')
        services.lift_restriction(self.staff, restriction.pk, 'resolved')
        self.assertEqual(self.events('identity.seller_context_status_changed'), [])

    def test_full_suspension_keeps_its_visibility_events_and_flags_the_restriction_event(self):
        first = self.impose('FULL_SUSPENSION')
        self.impose('FULL_SUSPENSION')
        services.lift_restriction(self.staff, first.pk, 'resolved')
        self.assertEqual([e.payload['suspension_event'] for e in self.events()], [True, False, False])
        self.assertEqual([e.payload['reason'] for e in self.events('identity.seller_context_status_changed')], ['suspended'])

    def test_introspection_no_plan_price_or_entitlement_reaches_the_restriction_services(self):
        import inspect

        forbidden = {'plan', 'plan_id', 'price', 'amount', 'entitlement', 'subscription', 'payment'}
        for func in (
            services.impose_restriction, services.lift_restriction, services.update_restriction_disclosure,
            services.impose_system_restriction, services.lift_system_restrictions, services.list_restrictions_for_members,
        ):
            with self.subTest(func=func.__name__):
                self.assertFalse(forbidden & set(inspect.signature(func).parameters))


    def test_no_commercial_module_is_imported_by_the_restriction_services(self):
        from pathlib import Path

        text = Path(restrictions.__file__).read_text(encoding='utf-8')
        for forbidden in ('apps.payments', 'apps.entitlements', 'apps.subscriptions', 'apps.billing', 'apps.visibility'):
            self.assertNotIn(forbidden, text)

    def test_a_change_of_primary_administrator_lifts_nothing(self):
        """Q17 : remplacer l'administrateur principal n'annule pas une restriction indépendante."""
        self.impose('PUBLICATION_BLOCK')
        self.impose('FULL_SUSPENSION')
        newcomer = make_user('newowner')
        Membership.objects.create(organization=self.org, user=newcomer, role=OWNER)
        services.leave_organization(self.owner, self.org.pk)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'FULL_SUSPENSION,PUBLICATION_BLOCK')
        self.assertEqual(OrganizationRestriction.objects.filter(status='ACTIVE').count(), 2)


class SystemRestrictionTests(RestrictionBase):
    def test_only_the_closed_list_of_system_origins_is_accepted(self):
        for source in ('staff', 'report', 'legacy_status', 'payment_failed', 'abuse_signal', 'note', ''):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    services.impose_system_restriction(self.org, 'PUBLICATION_BLOCK', 'governance', source)
        self.assertEqual(OrganizationRestriction.objects.count(), 0)

    def test_governance_and_restoration_origins_are_idempotent_and_have_no_actor(self):
        first = services.impose_system_restriction(self.org, 'PUBLICATION_BLOCK', 'governance', 'governance')
        again = services.impose_system_restriction(self.org, 'PUBLICATION_BLOCK', 'governance', 'governance')
        self.assertEqual(first.pk, again.pk)
        self.assertEqual((first.imposed_by, first.source_type, first.disclosure, first.communicated_reason),
                         (None, 'governance', 'STANDARD', ''))
        hidden = services.impose_system_restriction(
            self.org, 'PUBLIC_VISIBILITY_HIDDEN', 'verification_identity', 'restoration',
        )
        self.assertEqual(hidden.source_type, 'restoration')
        self.assertEqual(OrganizationRestriction.objects.count(), 2)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'PUBLICATION_BLOCK,PUBLIC_VISIBILITY_HIDDEN')
        self.assertTrue(self.org.public_visibility_blocked)
        self.assertEqual(self.events()[0].payload['actor_id'], None)
        self.assertEqual(AuditLog.objects.filter(action='ORG_RESTRICTION_IMPOSED', actor=None).count(), 2)

    def test_lifting_system_restrictions_never_touches_those_of_the_staff(self):
        staff_made = self.impose('PUBLICATION_BLOCK')
        services.impose_system_restriction(self.org, 'PUBLICATION_BLOCK', 'governance', 'governance')
        services.impose_system_restriction(self.org, 'PUBLIC_VISIBILITY_HIDDEN', 'verification_identity', 'restoration')
        self.assertEqual(services.lift_system_restrictions(self.org, 'governance', 'governance_restored'), 1)
        self.assertEqual(services.lift_system_restrictions(self.org, 'governance', 'governance_restored'), 0)  # idempotente
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'PUBLICATION_BLOCK,PUBLIC_VISIBILITY_HIDDEN')
        self.assertEqual(services.lift_system_restrictions(self.org, 'restoration', 'reverification_done'), 1)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'PUBLICATION_BLOCK')
        self.assertEqual(OrganizationRestriction.objects.get(pk=staff_made.pk).status, 'ACTIVE')
        with self.assertRaises(ValueError):
            services.lift_system_restrictions(self.org, 'staff', 'resolved')


class ExpiryTests(RestrictionBase):
    def test_the_command_expires_a_targeted_restriction_and_is_idempotent(self):
        restriction = self.impose('PUBLICATION_BLOCK', ends_at=timezone.now() + timedelta(days=1))
        call_command('sync_organization_restrictions', verbosity=0)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'PUBLICATION_BLOCK')  # pas encore échue
        OrganizationRestriction.objects.filter(pk=restriction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        call_command('sync_organization_restrictions', verbosity=0)
        call_command('sync_organization_restrictions', verbosity=0)
        restriction.refresh_from_db()
        self.org.refresh_from_db()
        self.assertEqual((restriction.status, restriction.lift_reason), ('EXPIRED', 'expired'))
        self.assertEqual(self.org.active_restriction_measures, '')
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (None, None))
        self.assertEqual(AuditLog.objects.filter(action='ORG_RESTRICTION_EXPIRED', actor=None).count(), 1)
        self.assertEqual([e.payload['change'] for e in self.events()], ['imposed', 'expired'])
        self.assertIsNone(self.events()[1].payload['actor_id'])

    def test_the_stale_summary_fails_closed_until_the_command_runs(self):
        """Écart maximal = la période du cron, en échec FERMÉ : la mesure reste appliquée, jamais levée trop tôt."""
        restriction = self.impose('PUBLICATION_BLOCK', ends_at=timezone.now() + timedelta(days=1))
        OrganizationRestriction.objects.filter(pk=restriction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (DENY_RESTRICTION, 'PUBLICATION_BLOCK'))
        services.expire_organization_restrictions()
        self.assertEqual(self.code_and_measure(self.editor, 'offer.publish'), (None, None))

    def test_summary_is_resynchronised_for_every_measure(self):
        self.impose('PUBLICATION_BLOCK')
        self.impose('PUBLIC_VISIBILITY_HIDDEN')
        Organization.objects.filter(pk=self.org.pk).update(active_restriction_measures='', public_visibility_blocked=False)
        self.assertEqual(services.sync_restriction_summaries(), 1)
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, 'PUBLICATION_BLOCK,PUBLIC_VISIBILITY_HIDDEN')
        self.assertTrue(self.org.public_visibility_blocked)

    def test_an_expired_targeted_restriction_is_not_a_suspension_event(self):
        restriction = self.impose('PUBLICATION_BLOCK', ends_at=timezone.now() + timedelta(days=1))
        OrganizationRestriction.objects.filter(pk=restriction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        services.expire_organization_restrictions()
        self.assertEqual(self.events('identity.seller_context_status_changed'), [])


class BuyerEntriesTests(RestrictionBase):
    """`ensure_seller_context_accepts_contact(kind)` : refus NEUTRE d'un acheteur, jamais `DENY_RESTRICTION`."""

    EXPECTED_REFUSED = {
        'CONTACT_BLOCK': {'contact', 'reveal', 'exchange'},
        'MESSAGING_BLOCK': {'contact', 'exchange', 'message'},
    }

    def refused(self, kind):
        try:
            services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk, kind=kind)
        except CodedAPIException as exc:
            return exc
        return None

    def test_kind_matrix_for_every_measure(self):
        for measure in TARGETED:
            lift_all(self.org)
            make_suspended(self.org, measure=measure)
            for kind in ('contact', 'reveal', 'exchange', 'message'):
                with self.subTest(measure=measure, kind=kind):
                    error = self.refused(kind)
                    if kind in self.EXPECTED_REFUSED.get(measure, set()):
                        self.assertEqual(
                            (error.status_code, error.get_codes()), (403, 'seller_contact_unavailable'),
                        )
                        self.assertFalse(hasattr(error, 'measure'))
                        self.assertEqual(error.extra, {})
                    else:
                        self.assertIsNone(error)

    def test_the_default_kind_is_contact_and_an_unknown_kind_is_a_programming_error(self):
        make_suspended(self.org, measure='CONTACT_BLOCK')
        with self.assertRaises(CodedAPIException):
            services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk)
        with self.assertRaises(ValueError):
            services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk, kind='autre')

    def test_suspension_and_lifecycle_keep_their_own_refusals(self):
        make_suspended(self.org, measure='CONTACT_BLOCK')
        make_suspended(self.org)  # suspension totale en plus : `DENY_SECURITY` prime
        with self.assertRaises(ContextDenied) as caught:
            services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk, kind='contact')
        self.assertEqual(caught.exception.get_codes(), DENY_SECURITY)
        lift_all(self.org)
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        make_closing(self.org)
        with self.assertRaises(ContextDenied) as caught:
            services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, self.org.pk, kind='message')
        self.assertEqual(caught.exception.get_codes(), 'DENY_OBJECT_STATE')

    def test_the_neutral_body_is_the_one_of_an_organization_without_channel(self):
        from apps.marketplace.services import SELLER_CONTACT_UNAVAILABLE

        make_suspended(self.org, measure='CONTACT_BLOCK')
        error = self.refused('contact')
        self.assertEqual(str(error.detail), SELLER_CONTACT_UNAVAILABLE)

    def test_a_person_or_provider_context_is_unaffected(self):
        services.ensure_seller_context_accepts_contact('USER', self.owner.pk, kind='contact')
        services.ensure_seller_context_accepts_contact(CONTEXT_ORGANIZATION, 'pas-un-uuid', kind='contact')

    def test_contact_block_empties_the_channels_but_messaging_block_does_not(self):
        key = (CONTEXT_ORGANIZATION, self.org.pk)
        self.assertEqual(services.get_context_allowed_channels([key])[key], ['MESSAGE'])
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        self.assertEqual(services.get_context_allowed_channels([key])[key], ['MESSAGE'])
        lift_all(self.org)
        make_suspended(self.org, measure='CONTACT_BLOCK')
        self.assertEqual(services.get_context_allowed_channels([key])[key], [])


class BatchReadersTests(RestrictionBase):
    def capable(self, user, capability):
        return (CONTEXT_ORGANIZATION, self.org.pk) in services.get_capable_contexts(user.pk, capability)

    def test_capable_contexts_follow_the_targeted_measures(self):
        self.assertTrue(self.capable(self.editor, 'review.reply'))
        make_suspended(self.org, measure='REVIEW_REPLY_BLOCK')
        self.assertFalse(self.capable(self.editor, 'review.reply'))
        self.assertTrue(self.capable(self.editor, 'offer.edit'))
        self.assertTrue(self.capable(self.editor, 'offer.delete'))

    def test_the_inbox_stays_readable_under_messaging_block(self):
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        self.assertIn(self.org.pk, services.get_accessible_organization_ids(self.owner.pk, 'message.reply'))

    def test_contexts_listing_splits_capabilities_after_a_real_pose(self):
        self.impose('PUBLICATION_BLOCK')
        item = next(c for c in services.get_contexts_for_user(self.editor) if c.id == self.org.pk)
        self.assertEqual(
            item.restricted_capabilities,
            ('event.edit', 'event.publish', 'job.edit', 'job.publish', 'job.withdraw', 'offer.edit', 'offer.publish'))
        self.assertNotIn('offer.publish', item.capabilities)


class AdminTests(TeamTestBase):
    """Back-office complet (ADR 0011 §9) : poser, modifier, lever, gérer les catégories, toujours par les services."""

    def setUp(self):
        super().setUp()
        from .models import User

        self.root = User.objects.create_superuser(email='root@example.com', password='x', full_name='Root')
        self.client.force_login(self.root)

    def post_org_action(self, **data):
        base = {'action': 'restrict_selected', '_selected_action': [str(self.org.pk)], 'apply': '1',
                'measure': 'PUBLICATION_BLOCK', 'category': 'other', 'disclosure': 'STANDARD',
                'appeal_mode': 'SUPPORT_REQUEST', 'communicated_reason': '', 'required_action': '',
                'required_action_detail': '', 'ends_at': '', 'internal_note': ''}
        return self.client.post('/admin/identity/organization/', {**base, **data}, follow=True)

    def test_restrict_action_poses_every_targeted_measure_through_the_service(self):
        for measure in TARGETED:
            response = self.post_org_action(measure=measure, communicated_reason='Motif', internal_note='Note')
            with self.subTest(measure=measure):
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "1 organisation(s) modifiée(s).")
        self.assertEqual(OrganizationRestriction.objects.filter(organization=self.org).count(), len(TARGETED))
        self.assertEqual(AuditLog.objects.filter(action='ORG_RESTRICTION_IMPOSED', context_id=self.org.pk).count(), len(TARGETED))
        restriction = OrganizationRestriction.objects.get(measure='MESSAGING_BLOCK')
        self.assertEqual((restriction.imposed_by, restriction.communicated_reason), (self.root, 'Motif'))

    def test_the_action_shows_the_refusal_of_an_incompatible_combination(self):
        response = self.post_org_action(measure='PROFILE_EDIT_BLOCK', required_action='UPDATE_PROFILE')
        self.assertContains(response, "Action impossible sous cette mesure.")
        self.assertEqual(OrganizationRestriction.objects.count(), 0)

    def test_the_form_is_a_closed_list(self):
        response = self.post_org_action(measure='INCONNUE')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(OrganizationRestriction.objects.count(), 0)
        response = self.post_org_action(category='inconnue')
        self.assertEqual(OrganizationRestriction.objects.count(), 0)

    def test_without_the_permission_the_action_does_nothing(self):
        from django.contrib.auth.models import Permission

        viewer = make_user('viewer', is_staff=True)
        viewer.user_permissions.add(*Permission.objects.filter(codename__in=['view_organization']))
        self.client.force_login(viewer)
        self.post_org_action()
        self.assertEqual(OrganizationRestriction.objects.count(), 0)

    def test_lift_and_update_actions_on_the_restrictions(self):
        restriction = self.impose_by_root('PUBLICATION_BLOCK')
        url = '/admin/identity/organizationrestriction/'
        response = self.client.post(url, {
            'action': 'update_selected', '_selected_action': [str(restriction.pk)], 'apply': '1',
            'communicated_reason': 'Nouveau motif', 'disclosure': 'LIMITED', 'required_action': '', 'appeal_mode': '',
            'required_action_detail': '', 'ends_at': '',
        }, follow=True)
        self.assertContains(response, "1 restriction(s) traitée(s).")
        restriction.refresh_from_db()
        self.assertEqual((restriction.communicated_reason, restriction.disclosure), ('Nouveau motif', 'LIMITED'))
        self.assertTrue(AuditLog.objects.filter(action='ORG_RESTRICTION_UPDATED').exists())
        response = self.client.post(url, {
            'action': 'lift_selected', '_selected_action': [str(restriction.pk)], 'apply': '1', 'lift_reason': 'resolved',
        }, follow=True)
        self.assertContains(response, "1 restriction(s) traitée(s).")
        restriction.refresh_from_db()
        self.assertEqual(restriction.status, 'LIFTED')
        self.org.refresh_from_db()
        self.assertEqual(self.org.active_restriction_measures, '')

    def test_the_update_form_never_changes_measure_category_or_scope(self):
        from .admin import UpdateRestrictionForm

        self.assertFalse({'measure', 'category', 'scope_type', 'scope_id', 'internal_note'} & set(UpdateRestrictionForm.base_fields))

    def test_the_restriction_admin_is_read_only(self):
        restriction = self.impose_by_root('PUBLICATION_BLOCK')
        self.assertEqual(self.client.get('/admin/identity/organizationrestriction/add/').status_code, 403)
        self.assertEqual(self.client.post(f'/admin/identity/organizationrestriction/{restriction.pk}/delete/', {'post': 'yes'}).status_code, 403)
        page = self.client.get(f'/admin/identity/organizationrestriction/{restriction.pk}/change/')
        self.assertEqual(page.status_code, 200)

    def test_categories_are_editable_audited_and_never_deleted(self):
        category = RestrictionCategory.objects.get(code='other')
        url = f'/admin/identity/restrictioncategory/{category.pk}/change/'
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {
            'label': 'Autre motif modifié', 'explanation': 'Texte rédigé par l’analyste', 'default_required_action': 'AWAIT_REVIEW',
            'position': category.position, 'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        category.refresh_from_db()
        self.assertEqual((category.label, category.default_required_action, category.code), ('Autre motif modifié', 'AWAIT_REVIEW', 'other'))
        entry = AuditLog.objects.filter(action='SETTINGS_CHANGED', target_id=str(category.pk)).first()
        self.assertIsNotNone(entry)
        self.assertEqual(self.client.post(f'/admin/identity/restrictioncategory/{category.pk}/delete/', {'post': 'yes'}).status_code, 403)
        RestrictionCategory.objects.get(code='other')  # toujours là

    def test_a_category_cannot_take_an_unknown_default_action_nor_a_new_code_collision(self):
        category = RestrictionCategory.objects.get(code='other')
        url = f'/admin/identity/restrictioncategory/{category.pk}/change/'
        self.client.post(url, {'label': 'X', 'explanation': '', 'default_required_action': 'PIRATE', 'position': 1, 'is_active': 'on'})
        category.refresh_from_db()
        self.assertEqual(category.default_required_action, 'CONTACT_SUPPORT')
        added = self.client.post('/admin/identity/restrictioncategory/add/', {
            'code': 'nouvelle', 'label': 'Nouvelle', 'explanation': 'x', 'default_required_action': 'NONE', 'position': 50,
            'is_active': 'on',
        })
        self.assertEqual(added.status_code, 302)
        self.assertTrue(RestrictionCategory.objects.filter(code='nouvelle').exists())
        self.assertEqual(self.client.post('/admin/identity/restrictioncategory/add/', {
            'code': 'nouvelle', 'label': 'Doublon', 'explanation': '', 'default_required_action': 'NONE', 'position': 51,
        }).status_code, 200)  # code déjà pris : le formulaire est réaffiché
        self.assertEqual(RestrictionCategory.objects.filter(code='nouvelle').count(), 1)

    def impose_by_root(self, measure):
        return services.impose_restriction(self.root, self.org.pk, measure, 'other')

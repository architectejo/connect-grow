"""ECA-06-S4 : membres désignés au contrôle des entrées d'un événement (CA-1 à CA-13 et cas limites).

Plus les suites de l'audit d'ECA-06-S3 (ECA-06-H : retirer une seule capacité, ancien éditeur) et l'effacement des
désignations avec l'événement (ECA-06-S7-H).
"""
import inspect
import re
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.identity import capabilities
from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization
from apps.identity.testing import make_closing, make_suspended
from apps.moderation.models import AuditLog, Sanction
from apps.payments import plans_services
from apps.payments.tests_plans import PlanBase
from apps.platform_core.models import FeatureFlag

from . import services, tokens
from . import tests_capabilities as matrix
from .models import Event, EventsSettings, EventStaffAssignment, Ticket, TicketOrder, TicketType
from .tests_capabilities import OK, PERMISSION, undone


class StaffBase(matrix.EventRightsBase):
    """Organisation et événements du témoin des droits ; `doors` a son contrôle ouvert et un billet valide."""

    def setUp(self):
        self.target = self.events[CONTEXT_ORGANIZATION]
        self.doors = self.target['doors']
        self.member = self.users['MEMBER']

    def as_(self, actor):
        return self.client_for(self.users[actor] if isinstance(actor, str) else actor)

    def membership(self, user):
        return Membership.objects.get(organization=self.org, user=user)

    def staff_url(self, event=None):
        return reverse('events-staff', args=[event or self.doors])

    def assign(self, user=None, actor='OWNER', event=None, membership_id=None):
        membership_id = membership_id or self.membership(user or self.member).pk
        return self.as_(actor).post(self.staff_url(event), {'membership_id': str(membership_id)}, format='json')

    def revoke(self, assignment_id, actor='OWNER', event=None):
        return self.as_(actor).delete(reverse('events-staff-detail', args=[event or self.doors, assignment_id]))

    def listed(self, actor='OWNER', event=None):
        return self.as_(actor).get(self.staff_url(event))

    def info(self, user=None, event=None):
        return self.as_(user or self.member).get(reverse('events-check-in', args=[event or self.doors]))

    def scan(self, user=None, token=None, event=None):
        return self.as_(user or self.member).post(
            reverse('events-check-in', args=[event or self.doors]),
            {'token': token or self.target['token']}, format='json')

    def verify(self, user=None):
        return self.as_(user or self.member).post(
            reverse('events-verify-ticket', args=[self.doors]), {'token': self.target['token']}, format='json')

    def mine(self, user=None, **headers):
        return self.as_(user or self.member).get(reverse('events-my-check-ins'), **headers)

    def ticket_status(self):
        return Ticket.objects.get(event_id=self.doors).status

    def audits(self, action):
        return AuditLog.objects.filter(action=action, target_id=self.doors)

    def assertCode(self, response, status, code):
        self.assertEqual((response.status_code, response.json().get('code')), (status, code), response.content)

    def assertRefusedScan(self, response, status=404, code='not_found'):
        self.assertCode(response, status, code)
        self.assertEqual(self.ticket_status(), Ticket.VALID)


class DesignatedMemberTests(StaffBase):
    def test_a_designated_member_scans_and_verifies_at_the_next_request(self):  # CA-1
        self.assertRefusedScan(self.scan())
        self.assertEqual(self.assign().status_code, 201)
        self.assertEqual(self.verify().json()['status'], 'authentic')
        accepted = self.scan()
        self.assertEqual((accepted.status_code, accepted.json()['result']), (200, 'accepted'), accepted.content)
        self.assertEqual(accepted['Cache-Control'], 'private, no-store')
        self.assertEqual(Ticket.objects.get(event_id=self.doors).checked_in_by_id, self.member.pk)
        self.assertIn('via=staff', AuditLog.objects.get(action='TICKET_CHECKED_IN').details)
        self.assertIn('via=staff', AuditLog.objects.get(action='TICKET_VERIFIED').details)

    def test_the_designation_covers_one_event_only(self):  # CA-2
        self.assign(event=self.target['published'])
        self.assertRefusedScan(self.scan())
        self.assertCode(self.verify(), 404, 'not_found')
        self.assertCode(self.info(), 404, 'not_found')

    def test_an_undesignated_member_learns_nothing_and_an_analyst_is_told_why(self):
        analyst = self.users['ANALYST']
        self.assertRefusedScan(self.scan(self.member))
        self.assertRefusedScan(self.scan(analyst), 403, 'DENY_PERMISSION')
        self.assign(analyst)
        self.assertEqual(self.scan(analyst).status_code, 200)

    def test_every_management_route_stays_closed(self):  # CA-3
        self.assign()
        client = self.as_('MEMBER')
        published = self.target['published']
        for method, route, args in (
            ('get', 'events-manage-detail', [self.doors]), ('get', 'events-summary', [self.doors]),
            ('patch', 'events-manage-detail', [self.doors]), ('post', 'events-publish', [self.target['draft']]),
            ('post', 'events-postpone', [published]), ('post', 'events-cancel', [self.doors]),
            ('post', 'events-trash', [published]), ('post', 'events-ticket-types', [self.doors]),
            ('patch', 'events-ticket-type-detail', [self.doors, self.target['kind']]),
            ('get', 'events-staff', [self.doors]), ('post', 'events-staff', [self.doors]),
            ('delete', 'events-staff-detail', [self.doors, uuid.uuid4()]),
        ):
            with self.subTest(method=method, route=route), undone():
                response = getattr(client, method)(reverse(route, args=args), {}, format='json')
                self.assertCode(response, 403, 'DENY_PERMISSION')

    def test_the_control_screen_gives_the_event_and_the_entries_only(self):  # CA-4
        self.assign()
        before = self.info()
        self.assertEqual(before.status_code, 200, before.content)
        body = before.json()
        self.assertEqual(set(body), {'event', 'check_in_opens_at', 'checked_in'})
        self.assertEqual(set(body['event']), {'id', 'title', 'status', 'starts_at', 'ends_at', 'venue_name'})
        self.assertEqual(body['checked_in'], 0)
        self.scan()
        self.assertEqual(self.info().json()['checked_in'], 1)

    def test_no_answer_served_to_a_controller_carries_a_holder_or_an_amount(self):
        buyer = self.make_user('detentrice-secrete')
        order = TicketOrder.objects.get(event_id=self.doors)
        TicketOrder.objects.filter(pk=order.pk).update(buyer_id=buyer.pk, total_amount=4242, unit_price=4242)
        Ticket.objects.filter(event_id=self.doors).update(holder_id=buyer.pk)
        self.assign()
        bodies = [r.content.decode() for r in (self.info(), self.verify(), self.scan(), self.scan(), self.mine())]
        for body in bodies:
            for secret in (buyer.email, buyer.full_name, str(buyer.pk), '4242', self.member.email):
                self.assertNotIn(secret, body)

    def test_revoked_removed_or_gone_members_are_refused_and_the_ticket_stays_valid(self):  # CA-5
        assignment_id = self.assign().json()['id']
        for label, end in (
            ('révocation', lambda: self.revoke(assignment_id)),
            ('retrait', lambda: identity_services.revoke_member(
                self.users['OWNER'], self.org.pk, self.member.pk)),
            ('départ', lambda: identity_services.leave_organization(self.member, self.org.pk)),
        ):
            with self.subTest(cause=label), undone():
                end()
                self.assertRefusedScan(self.scan())
                self.assertCode(self.verify(), 404, 'not_found')
                self.assertCode(self.info(), 404, 'not_found')
                self.assertEqual(self.mine().json()['results'], [])

    def test_a_returning_member_does_not_get_the_old_designation_back(self):
        self.assign()
        Membership.objects.filter(organization=self.org, user=self.member).update(
            joined_at=timezone.now() + timedelta(seconds=1))
        self.assertRefusedScan(self.scan())
        self.assertEqual(self.listed().json()['results'], [])
        self.assertEqual(self.mine().json()['results'], [])
        Membership.objects.filter(organization=self.org, user=self.member).update(joined_at=timezone.now())
        again = self.assign()
        self.assertEqual(again.status_code, 201, again.content)
        self.assertEqual(EventStaffAssignment.objects.count(), 1)
        self.assertEqual(self.scan().status_code, 200)

    def test_a_revocation_between_the_check_and_the_write_cancels_the_entry(self):  # CA-6
        self.assign()
        original, calls = services.authorize_check_in, []

        def revoke_after_first(user, event_id):
            if calls:
                EventStaffAssignment.objects.update(status=EventStaffAssignment.REVOKED)
            calls.append(1)
            return original(user, event_id)

        with mock.patch.object(services, 'authorize_check_in', revoke_after_first):
            self.assertRefusedScan(self.scan())
        self.assertEqual(len(calls), 2)
        self.assertFalse(AuditLog.objects.filter(action='TICKET_CHECKED_IN').exists())

    def test_a_promotion_then_a_demotion_keeps_the_designation(self):
        self.assign()
        for role in ('EDITOR', 'MEMBER'):
            Membership.objects.filter(organization=self.org, user=self.member).update(role=role)
            with self.subTest(role=role):
                self.assertEqual(self.info().status_code, 200)

    def test_suspension_closure_and_sanction_still_block(self):
        self.assign()
        for label, block, code in (
            ('suspension', lambda: make_suspended(self.organization()), 'DENY_SECURITY'),
            ('fermeture', lambda: make_closing(self.organization()), 'DENY_OBJECT_STATE'),
            ('sanction', lambda: Sanction.objects.create(
                user=self.member, sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='x'), 'DENY_SECURITY'),
        ):
            with self.subTest(cause=label), undone():
                block()
                self.assertRefusedScan(self.scan(), 403, code)
                self.assertCode(self.info(), 403, code)
                self.assertEqual(self.mine().json()['results'], [])

    def test_a_publication_block_leaves_the_control_open(self):
        self.assign()
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.assertEqual(len(self.mine().json()['results']), 1)
        self.assertEqual(self.scan().status_code, 200)

    def test_a_cancelled_event_admits_nobody(self):
        self.assign()
        self.assertEqual(self.as_('OWNER').post(
            reverse('events-cancel', args=[self.doors]), {}, format='json').status_code, 200)
        response = self.scan()
        self.assertCode(response, 409, 'ticket_cancelled')
        self.assertEqual(self.info().json()['event']['status'], 'CANCELLED')


class DesignationTests(StaffBase):
    def test_the_answer_and_the_list_name_the_member_without_contact_details(self):
        created = self.assign().json()
        membership = self.membership(self.member)
        self.assertEqual(set(created), {'id', 'membership_id', 'display_name', 'role', 'joined_at', 'assigned_at'})
        self.assertEqual((created['membership_id'], created['role']), (str(membership.pk), 'MEMBER'))
        listed = self.listed('ADMIN')
        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertEqual(listed.json()['results'], [created])
        self.assertEqual(listed['Cache-Control'], 'private, no-store')
        self.assertNotIn(self.member.email, listed.content.decode())

    def test_only_owners_and_administrators_manage_the_team(self):  # CA-7
        assignment_id = self.assign(actor='ADMIN').json()['id']
        for actor, code, status in (('EDITOR', 'DENY_PERMISSION', 403), ('ANALYST', 'DENY_PERMISSION', 403),
                                    ('MEMBER', 'DENY_PERMISSION', 403), ('STRANGER', 'not_found', 404),
                                    ('PROVIDER', 'not_found', 404)):
            with self.subTest(actor=actor):
                self.assertCode(self.assign(self.users['ANALYST'], actor=actor), status, code)
                self.assertCode(self.listed(actor), status, code)
                self.assertCode(self.revoke(assignment_id, actor=actor), status, code)
        anonymous = APIClient()
        self.assertEqual(anonymous.get(self.staff_url()).status_code, 401)
        self.assertEqual(anonymous.get(reverse('events-check-in', args=[self.doors])).status_code, 401)
        self.assertEqual(anonymous.get(reverse('events-my-check-ins')).status_code, 401)

    def test_anyone_who_is_not_an_active_member_gets_the_same_refusal(self):  # CA-8
        other = Organization.objects.create(name='Autre organisation', org_type='ENTREPRISE')
        elsewhere = Membership.objects.create(organization=other, user=self.users['STRANGER'], role='MEMBER')
        former = self.membership(self.users['ANALYST'])
        Membership.objects.filter(pk=former.pk).update(status=Membership.STATUS_REVOKED)
        inactive = self.membership(self.users['EDITOR'])
        type(self.member).objects.filter(pk=self.users['EDITOR'].pk).update(is_active=False)
        bodies = []
        for value in (uuid.uuid4(), elsewhere.pk, former.pk, inactive.pk, 'pas-un-identifiant'):
            response = self.assign(membership_id=value)
            self.assertEqual(response.status_code, 400, response.content)
            bodies.append(response.json())
        self.assertIn('membership_id', str(bodies[0]))
        self.assertEqual(len({str(body) for body in bodies}), 1)
        missing = self.as_('OWNER').post(self.staff_url(), {}, format='json')
        self.assertEqual((missing.status_code, missing.json()), (400, bodies[0]))
        self.assertFalse(EventStaffAssignment.objects.exists())

    def test_a_provider_has_no_control_team(self):  # CA-9
        event = self.events[CONTEXT_PROVIDER]['doors']
        for response in (
            self.listed('PROVIDER', event=event), self.assign(actor='PROVIDER', event=event),
            self.revoke(uuid.uuid4(), actor='PROVIDER', event=event),
        ):
            self.assertCode(response, 409, 'event_staff_not_supported')
        self.assertEqual(self.info(self.users['PROVIDER'], event=event).status_code, 200)

    def test_sending_twice_makes_one_designation_and_one_audit_line(self):  # CA-10, CA-11
        first, second = self.assign(), self.assign()
        self.assertEqual((first.status_code, second.status_code), (201, 200), second.content)
        self.assertEqual(first.json(), second.json())
        self.assertEqual((EventStaffAssignment.objects.count(), self.audits('EVENT_STAFF_ASSIGNED').count()), (1, 1))
        entry = self.audits('EVENT_STAFF_ASSIGNED').get()
        self.assertEqual((entry.actor_id, entry.context_id), (self.users['OWNER'].pk, self.org.pk))
        self.assertEqual(entry.details, f"assignment={first.json()['id']}; user={self.member.pk}")

        self.assertEqual(self.revoke(first.json()['id']).status_code, 204)
        self.assertEqual(self.revoke(first.json()['id']).status_code, 204)
        entry = self.audits('EVENT_STAFF_REVOKED').get()  # une seule ligne
        self.assertEqual(entry.details, f"assignment={first.json()['id']}; user={self.member.pk}")
        row = EventStaffAssignment.objects.get()
        self.assertEqual((row.status, row.revoked_by_id), (EventStaffAssignment.REVOKED, self.users['OWNER'].pk))
        self.assertEqual(self.assign().status_code, 201)
        row.refresh_from_db()
        self.assertEqual((row.status, row.revoked_at, row.revoked_by_id), (EventStaffAssignment.ACTIVE, None, None))

    def test_a_designation_of_another_event_is_not_found(self):
        assignment_id = self.assign().json()['id']
        self.assertCode(self.revoke(assignment_id, event=self.target['published']), 404, 'not_found')
        self.assertEqual(EventStaffAssignment.objects.get().status, EventStaffAssignment.ACTIVE)

    def test_cancelled_ended_and_trashed_events(self):
        assignment_id = self.assign().json()['id']
        with undone():
            Event.objects.filter(pk=self.doors).update(status=Event.CANCELLED)
            self.assertCode(self.assign(self.users['ANALYST']), 409, 'event_not_editable')
            self.assertEqual(self.revoke(assignment_id).status_code, 204)
        with undone():
            Event.objects.filter(pk=self.doors).update(ends_at=timezone.now() - timedelta(minutes=1))
            self.assertCode(self.assign(self.users['ANALYST']), 409, 'event_not_editable')
        with undone():
            Event.objects.filter(pk=self.doors).update(deleted_at=timezone.now())
            for response in (self.assign(self.users['ANALYST']), self.listed(), self.revoke(assignment_id),
                             self.info(), self.scan(), self.verify()):
                self.assertCode(response, 404, 'not_found')
            self.assertEqual(self.mine().json()['results'], [])
        self.assertEqual(self.scan().status_code, 200)  # restauré : la désignation vaut de nouveau

    def test_a_draft_event_accepts_a_designation(self):
        self.assertEqual(self.assign(event=self.target['draft']).status_code, 201)
        self.assertEqual(self.mine().json()['results'], [])  # visible après publication

    def test_a_plan_is_never_read(self):  # CA-12, règle 2
        self.assertEqual(self.assign().status_code, 201)  # organisation sans plan
        for module in (services.authorize_check_in, services.assign_staff, services.my_check_ins):
            self.assertNotRegex(inspect.getsource(module), r'plan|entitlement|subscription')

    def test_the_ceiling(self):
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.get_solo().pk, defaults={'max_staff_per_event': 2})
        first = self.assign()
        self.assertEqual(self.assign(self.users['ANALYST']).status_code, 201)
        refused = self.assign(self.users['EDITOR'])
        self.assertCode(refused, 409, 'event_staff_limit_reached')
        self.assertEqual(refused.json()['limit'], 2)
        self.assertEqual(self.assign().status_code, 200)  # déjà désigné, même au plafond
        with undone():
            self.revoke(first.json()['id'])
            self.assertEqual(self.assign(self.users['EDITOR']).status_code, 201)
        with undone():
            identity_services.leave_organization(self.member, self.org.pk)
            self.assertEqual(self.assign(self.users['EDITOR']).status_code, 201)
        EventsSettings.objects.update(max_staff_per_event=1)
        self.assertEqual(len(self.listed().json()['results']), 2)  # personne n'est révoqué
        self.assertEqual(self.scan().status_code, 200)

    def test_team_changes_block_refuses_only_the_addition(self):
        assignment_id = self.assign().json()['id']
        with undone():
            make_suspended(self.organization(), measure='TEAM_CHANGES_BLOCK')
            refused = self.assign(self.users['ANALYST'])
            self.assertCode(refused, 403, 'DENY_RESTRICTION')
            self.assertEqual(refused.json()['measure'], 'TEAM_CHANGES_BLOCK')
            self.assertEqual(len(self.listed().json()['results']), 1)
            self.assertCode(self.listed('EDITOR'), 403, 'DENY_PERMISSION')
            self.assertCode(self.revoke(assignment_id, actor='STRANGER'), 404, 'not_found')
            self.assertEqual(self.revoke(assignment_id).status_code, 204)
        with undone():
            make_suspended(self.organization(), measure='TEAM_CHANGES_BLOCK')
            make_suspended(self.organization())
            for response in (self.assign(self.users['ANALYST']), self.listed(), self.revoke(assignment_id)):
                self.assertCode(response, 403, 'DENY_SECURITY')

    def test_only_reading_and_revoking_ignore_restrictions(self):
        sources = ''.join(
            path.read_text(encoding='utf-8') for path in Path(services.__file__).parent.glob('*.py')
            if not path.name.startswith('tests'))
        self.assertEqual(len(re.findall(r'ignore_restrictions=True', sources)), 2)
        for function in (services.list_staff, services.revoke_staff):
            self.assertIn('ignore_restrictions=True', inspect.getsource(function))

    def test_one_single_reader_authorizes_from_a_designation(self):
        source = inspect.getsource(services)
        self.assertEqual(len(re.findall(r'_is_designated\(', source)), 2)  # définition et `authorize_check_in`


class StaffListQueryTests(StaffBase):
    def test_the_number_of_queries_does_not_grow_with_the_team(self):
        self.assign()
        with CaptureQueriesContext(connection) as one:
            self.listed()
        expected = len(one)  # lu aussitôt : les requêtes HTTP suivantes vident le journal
        for role in ('ANALYST', 'EDITOR', 'ADMIN'):
            self.assertEqual(self.assign(self.users[role]).status_code, 201)
        with self.assertNumQueries(expected):
            self.assertEqual(len(self.listed().json()['results']), 4)


class FeatureSwitchTests(StaffBase):
    def test_reads_stay_open_and_writes_follow_the_switches(self):
        assignment_id = self.assign().json()['id']
        for key, verify_open, team_open in (('ticketing', True, True), ('events', False, False)):
            with self.subTest(switch=key), undone():
                FeatureFlag.objects.update_or_create(key=key, defaults={'enabled': False})
                for response in (self.info(), self.mine(), self.listed()):
                    self.assertEqual(response.status_code, 200, response.content)
                self.assertRefusedScan(self.scan(), 403, 'feature_disabled')
                self.assertEqual(self.verify().status_code, 200 if verify_open else 403)
                self.assertEqual(self.assign(self.users['ANALYST']).status_code, 201 if team_open else 403)
                self.assertEqual(self.revoke(assignment_id).status_code, 204 if team_open else 403)


class PaidPlanTests(PlanBase):
    """Règle 2 : désigner, scanner et le plafond, avant et après l'activation du plan le plus élevé."""

    def test_a_paid_plan_changes_neither_the_designation_nor_the_scan_nor_the_ceiling(self):
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.get_solo().pk, defaults={'max_staff_per_event': 1})
        first, second = self.member('MEMBER'), self.member('ANALYST')
        starts_at = timezone.now() + timedelta(hours=2)
        event = Event.objects.create(
            organizer_context_type=CONTEXT_ORGANIZATION, organizer_context_id=self.org.pk, created_by_id=self.owner.pk,
            title='Concert', description='Une soirée fictive.', city_id=uuid.uuid4(), venue_name='Salle',
            starts_at=starts_at, ends_at=starts_at + timedelta(hours=3), status=Event.PUBLISHED,
            published_at=timezone.now())
        kind = TicketType.objects.create(event=event, name='Entrée', price=0, currency='USD', quota=10)
        order = TicketOrder.objects.create(
            event=event, ticket_type=kind, buyer_id=uuid.uuid4(), quantity=2, unit_price=0, total_amount=0,
            currency='USD', status=TicketOrder.CONFIRMED, idempotency_key='plan-fixture')
        tickets = [Ticket.objects.create(
            order=order, sequence=n, event=event, ticket_type=kind, holder_id=order.buyer_id) for n in range(2)]

        def check(ticket, expected):
            member_id = Membership.objects.get(organization=self.org, user=first).pk
            url = reverse('events-staff', args=[event.pk])
            owner = self.client_for(self.owner)
            designated = owner.post(url, {'membership_id': str(member_id)}, format='json')
            self.assertEqual(designated.status_code, expected, designated.content)
            over = owner.post(url, {'membership_id': str(Membership.objects.get(
                organization=self.org, user=second).pk)}, format='json')
            self.assertEqual((over.status_code, over.json()['limit']), (409, 1), over.content)
            scanned = self.client_for(first).post(
                reverse('events-check-in', args=[event.pk]), {'token': tokens.build_token(ticket.pk, event.pk)},
                format='json')
            self.assertEqual(scanned.status_code, 200, scanned.content)

        check(tickets[0], 201)
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        limits = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)
        self.assertEqual(limits['CAP-ANALYTICS']['level'], 'ADVANCED')  # le plan est bien en vigueur
        check(tickets[1], 200)
        self.assertEqual(EventsSettings.get_solo().max_staff_per_event, 1)


class MyCheckInsTests(StaffBase):
    def test_my_controls_lists_the_coming_events_and_hides_long_ended_ones(self):  # CA-13
        published = self.target['published']
        for event in (published, self.doors, self.target['draft']):
            self.assertEqual(self.assign(event=event).status_code, 201)
        response = self.mine(HTTP_X_CONTEXT=f'{CONTEXT_PROVIDER}:{uuid.uuid4()}')  # en-tête ignoré
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        rows = response.json()['results']
        self.assertEqual([row['event']['id'] for row in rows], [str(self.doors), str(published)])
        self.assertEqual(set(rows[0]), {'event', 'organizer', 'check_in_opens_at'})
        self.assertEqual(rows[0]['organizer'], {'id': str(self.org.pk), 'display_name': 'Atelier Démo'})

        now = timezone.now()
        Event.objects.filter(pk=self.doors).update(
            starts_at=now - timedelta(hours=8), ends_at=now - timedelta(hours=5))
        self.assertEqual(len(self.mine().json()['results']), 2)  # terminé dans le délai (12 h)
        settings_pk = EventsSettings.get_solo().pk
        EventsSettings.objects.filter(pk=settings_pk).update(check_in_listed_hours_after=4)
        self.assertEqual([r['event']['id'] for r in self.mine().json()['results']], [str(published)])
        self.assertRefusedScan(self.scan())  # même délai pour le contrôle par désignation

    def test_a_designation_dies_after_the_delay_but_a_role_does_not(self):
        analyst = self.users['ANALYST']
        self.assign()
        self.assign(analyst)
        now = timezone.now()
        Event.objects.filter(pk=self.doors).update(
            starts_at=now - timedelta(hours=20), ends_at=now - timedelta(hours=11))
        self.assertEqual(self.info().status_code, 200)  # encore dans le délai (12 h)
        self.assertEqual(self.verify().status_code, 200)
        Event.objects.filter(pk=self.doors).update(ends_at=now - timedelta(hours=13))
        for response in (self.info(), self.verify()):
            self.assertCode(response, 404, 'not_found')
        self.assertRefusedScan(self.scan())
        self.assertRefusedScan(self.scan(analyst), 403, 'DENY_PERMISSION')
        self.assertEqual(self.info(self.users['EDITOR']).status_code, 200)
        self.assertEqual(self.scan(self.users['EDITOR']).status_code, 200)

    def test_a_role_without_designation_lists_nothing(self):
        self.assign()
        for actor in ('OWNER', 'EDITOR', 'STRANGER'):
            with self.subTest(actor=actor):
                self.assertEqual(self.mine(self.users[actor]).json()['results'], [])

    def test_the_number_of_queries_does_not_grow_with_the_list(self):
        self.assign()
        with CaptureQueriesContext(connection) as one:
            self.mine()
        expected = len(one)  # lu aussitôt : les requêtes HTTP suivantes vident le journal
        for days in (20, 21, 22):
            event = self.make_event(CONTEXT_ORGANIZATION, self.org.pk, Event.PUBLISHED, timedelta(days=days))
            self.assign(event=event.pk)
        with self.assertNumQueries(expected):
            self.assertEqual(len(self.mine().json()['results']), 4)


class ErasureTests(StaffBase):
    """ECA-06-S7-H : les désignations partent avec l'événement, pas avec sa mise à la corbeille."""

    def test_deleting_or_purging_an_event_erases_its_designations(self):
        draft = self.target['draft']
        self.assign(event=draft)
        client = self.as_('OWNER')
        self.assertEqual(client.post(reverse('events-trash', args=[draft])).status_code, 200)
        self.assertEqual(EventStaffAssignment.objects.count(), 1)
        with undone():
            response = client.post(reverse('events-delete', args=[draft]), {'confirm': True}, format='json')
            self.assertEqual(response.status_code, 204, response.content)
            self.assertFalse(EventStaffAssignment.objects.exists())
        Event.objects.filter(pk=draft).update(deleted_at=timezone.now() - timedelta(days=40))
        self.assertEqual(services.purge_trash(), (1, 0))
        self.assertFalse(EventStaffAssignment.objects.exists())
        self.assertEqual(AuditLog.objects.filter(action='EVENT_STAFF_ASSIGNED').count(), 1)  # le journal reste


class SingleCapabilityTests(matrix.EventRightsBase):
    """ECA-06-H : retirer UNE capacité ne ferme que ses actions ; un ancien éditeur n'a plus rien."""

    NEEDS = {
        'event.view_internal': {'fiche gérée', 'bilan', 'liste gérée'},
        'event.publish': {'créer', 'publier'},
        'event.edit': {'modifier', 'reporter', 'ajouter un type de billet', 'modifier un type de billet'},
        'event.cancel': {'annuler'},
        'event.check_in': {'scanner', 'vérifier'},
        'event.delete': {'mettre à la corbeille'},
        'event.manage_staff': {'voir l’équipe'},
    }

    def setUp(self):
        self.clients = {actor: self.client_for(user) for actor, user in self.users.items()}

    def act(self, action):
        target = self.events[CONTEXT_ORGANIZATION]
        if action == 'mettre à la corbeille':
            return self.clients['OWNER'].post(reverse('events-trash', args=[target['draft']]))
        if action == 'voir l’équipe':
            return self.clients['OWNER'].get(reverse('events-staff', args=[target['doors']]))
        return matrix.EventActionsMatrixTests.perform(self, 'OWNER', action)

    def test_removing_one_capability_closes_its_actions_only(self):
        self.assertEqual(set(self.NEEDS), {c for c in capabilities.CAPABILITIES if c.startswith('event.')})
        actions = [*matrix.HTTP_ACTIONS, 'mettre à la corbeille', 'voir l’équipe']
        for capability, needed in self.NEEDS.items():
            with mock.patch.dict(capabilities.CAPABILITIES, {capability: frozenset()}):
                for action in actions:
                    with self.subTest(capability=capability, action=action), undone():
                        response = self.act(action)
                        outcome = matrix.http_outcome(response) if response.status_code != 200 else OK
                        self.assertEqual(outcome, PERMISSION if action in needed else OK)

    def test_a_former_editor_has_nothing_left(self):
        editor = self.users['EDITOR']
        Membership.objects.filter(organization=self.org, user=editor).update(status=Membership.STATUS_REVOKED)
        target = self.events[CONTEXT_ORGANIZATION]
        for action in matrix.HTTP_ACTIONS:
            expected = matrix.RELATION if action in ('créer', 'liste gérée') else matrix.NOT_FOUND
            with self.subTest(action=action), undone():
                self.assertEqual(
                    matrix.http_outcome(matrix.EventActionsMatrixTests.perform(self, 'EDITOR', action)), expected)
        response = self.clients['EDITOR'].get(reverse('events-check-in', args=[target['doors']]))
        self.assertEqual(matrix.http_outcome(response), matrix.NOT_FOUND)

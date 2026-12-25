"""Quota de membres d'équipe `CAP-TEAM-MEMBER` (ECA-03 Q3 ; plan ECA-03 §4.2, §5 à §7, §10, §11 tests 5, 7, 8, 9, 10 ;
ADR 0012 D1 à D7 ; règles 2 et 12).

Point unique d'accroissement : `_activate_membership` (ajout direct, acceptation d'une invitation, confirmation d'une
invitation Administrateur, réactivation). Côté gestionnaire : 403 `DENY_ENTITLEMENT`, corps complet, et trace
`ENTITLEMENT_LIMIT_REACHED` hors transaction (une par fenêtre). Côté invité : 409 `team_full` neutre, sans chiffres,
invitation restée `PENDING`. Autorisation d'abord, quota ensuite. Rien n'est jamais retiré au-delà de la limite.

Sauf `RealResolverTests` (résolveur de `payments`, socle gratuit semé), les tests remplacent le résolveur par une limite
de test (`self.limit`) : ils ne dépendent pas des valeurs de démonstration du catalogue."""
import inspect
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from datetime import timedelta
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import OperationalError, connections
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.common.contexts import (
    CONTEXT_ORGANIZATION, DENY_OBJECT_STATE, DENY_PERMISSION, DENY_RELATION, DENY_SECURITY, ContextDenied,
)
from apps.moderation.models import AuditLog, Sanction
from apps.notifications.models import Notification
from apps.payments.models import EntitlementsSettings  # interrupteur du back-office (test seulement)
from apps.platform_core import quotas
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now, quota_resolver

from . import invitations, organizations, services, tests_team as team
from .models import Membership, Organization, OrganizationInvitation, User
from .testing import set_org_status
from .tests_invitations import InvBase, url_invitation, url_invitations
from .tests_invitations_v2 import V2Base

OWNER, ADMIN, EDITOR, ANALYST, MEMBER = team.OWNER, team.ADMIN, team.EDITOR, team.ANALYST, 'MEMBER'
CAP = 'CAP-TEAM-MEMBER'
LIMIT_REACHED = 'ENTITLEMENT_LIMIT_REACHED'
GENERIC_DETAIL = "La limite incluse dans votre formule est atteinte pour cette action."
TEAM_FULL = {
    'detail': "Cette équipe ne peut pas accueillir de nouveau membre pour le moment. Contactez l'organisation.",
    'code': 'team_full',
}


def entitlement(limit, used, upgrade=True):
    return {'capability': CAP, 'reason': 'limit_reached', 'limit': limit, 'used': used, 'upgrade_available': upgrade}


def denied_body(limit, used, upgrade=True):
    return {'detail': GENERIC_DETAIL, 'code': 'DENY_ENTITLEMENT', 'entitlement': entitlement(limit, used, upgrade)}


def new_user(label):
    """Compte neuf à adresse unique (plusieurs par test)."""
    return team.make_user(f'{label}-{uuid.uuid4().hex[:8]}')


class QuotaBase(V2Base):
    """Équipe de base de `TeamBase` : 4 membres actifs (OWNER, ADMIN, EDITOR, ANALYST). Limite de test `self.limit`
    pour toute organisation (`CAP-TEAM-MEMBER` seulement) : 4 par défaut, l'équipe est donc pleine."""

    quotas_off = False
    limit = 4

    def setUp(self):
        super().setUp()
        swap = quota_resolver(self.resolve, upgrade=lambda *args: True)
        swap.__enter__()
        self.addCleanup(swap.__exit__, None, None, None)

    def resolve(self, holder_type, holder_id, capability):
        if capability == CAP and holder_type == CONTEXT_ORGANIZATION:
            return quotas.Limit(limit=self.limit)
        return None

    def used(self, org=None):
        return services.count_active_members((org or self.org).pk)

    def deny_add(self, actor=None, org=None, role=EDITOR):
        newcomer = new_user('nouveau')
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            services.add_member(actor or self.owner, (org or self.org).pk, newcomer.pk, role)
        return raised.exception

    def limit_traces(self):
        return AuditLog.objects.filter(action=LIMIT_REACHED)

    def invitation_while_room(self, **kwargs):
        """Invitation créée quand l'équipe a une place, puis l'équipe devient pleine (baisse de plan)."""
        self.limit = self.used() + 1
        invitation, token = self.make(**kwargs)
        self.limit = self.used()
        return invitation, token

    def assertCodeOf(self, exc, code):
        self.assertIsInstance(exc, APIException)
        self.assertEqual(exc.get_codes(), code, getattr(exc, 'detail', exc))


# --- Gestionnaire : ajout direct, réactivation, confirmation (corps complet DENY_ENTITLEMENT) ------------------------

class ManagerSideTests(QuotaBase):
    def test_add_member_is_refused_at_the_limit_with_the_full_body_and_nothing_written(self):
        newcomer = team.make_user('newcomer')
        audits, events = AuditLog.objects.count(), OutboxEvent.objects.count()
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            services.add_member(self.owner, self.org.pk, newcomer.pk, EDITOR)
        denial = raised.exception
        self.assertEqual((denial.status_code, denial.get_codes()), (403, 'DENY_ENTITLEMENT'))
        self.assertEqual(str(denial.detail), GENERIC_DETAIL)
        self.assertEqual(denial.extra, {'entitlement': entitlement(4, 4)})
        self.assertFalse(Membership.objects.filter(user=newcomer).exists())
        self.assertEqual(OutboxEvent.objects.count(), events)  # ni événement, ni notification à venir
        self.assertEqual(AuditLog.objects.count(), audits + 1)  # la seule trace : le refus, pas d'ajout
        self.assertEqual(self.limit_traces().count(), 1)
        self.assertEqual(self.used(), 4)

    def test_add_member_passes_under_the_limit_then_is_refused_at_it(self):
        self.limit = 5
        membership = services.add_member(self.owner, self.org.pk, team.make_user('cinquieme').pk, EDITOR)
        self.assertEqual(membership.status, Membership.STATUS_ACTIVE)
        self.assertEqual(self.deny_add().extra['entitlement'], entitlement(5, 5))

    def test_reactivating_a_former_member_counts_as_a_new_one(self):
        self.limit = 5
        former, membership = self.add('ancien', EDITOR)
        services.revoke_member(self.owner, self.org.pk, former.pk)
        self.limit = 4
        with self.assertRaises(quotas.EntitlementDenied):
            services.add_member(self.owner, self.org.pk, former.pk, EDITOR)
        self.assertEqual(self.status_of(membership), Membership.STATUS_REVOKED)
        self.limit = 5  # hausse de la limite (achat d'un plan) : la même ligne est réactivée
        again = services.add_member(self.owner, self.org.pk, former.pk, EDITOR)
        self.assertEqual((again.pk, again.status), (membership.pk, Membership.STATUS_ACTIVE))

    def test_admin_confirmation_is_refused_at_the_limit_then_passes_after_a_raise(self):
        self.limit = 5
        invitation, _ = self.awaiting()  # aucune appartenance, aucune place occupée
        self.assertEqual(self.used(), 4)
        self.limit = 4
        audits = AuditLog.objects.count()
        response = self.confirm(OWNER, invitation)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json(), denied_body(4, 4))
        self.assertEqual(self.fresh(invitation).status, OrganizationInvitation.STATUS_AWAITING_CONFIRMATION)
        self.assertFalse(Membership.objects.filter(organization=self.org, user=self.invitee).exists())
        self.assertFalse(AuditLog.objects.filter(action__in=('INVITATION_CONFIRMED', 'MEMBERSHIP_ADDED')).exists())
        self.assertEqual(AuditLog.objects.count(), audits + 1)
        self.assertIn('operation=confirm_invitation', self.limit_traces().get().details)
        self.limit = 5
        response = self.confirm(OWNER, invitation)  # même code : la tentative refusée n'a rien consommé
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(Membership.objects.filter(
            organization=self.org, user=self.invitee, role=ADMIN, status=Membership.STATUS_ACTIVE,
        ).exists())

    def test_admin_acceptance_occupies_no_seat_and_is_not_refused(self):
        _, token = self.invitation_while_room(invite_role=ADMIN)
        response = self.accept(token)
        self.assertEqual(response.status_code, 202, response.content)  # le quota s'applique à la confirmation
        self.assertEqual(self.used(), 4)


# --- Création d'invitation : contrôle d'information -----------------------------------------------------------------

class CreateInvitationQuotaTests(QuotaBase):
    def test_creation_is_refused_at_the_limit_with_the_full_body(self):
        response = self.create()
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json(), denied_body(4, 4))
        self.assertFalse(OrganizationInvitation.objects.exists())
        self.assertIn('operation=create_invitation', self.limit_traces().get().details)

    def test_pending_invitations_do_not_count_and_stay_valid_when_the_team_is_full(self):
        self.limit = 5
        made = [self.make()[0] for _ in range(3)]  # trois invitations en attente : l'usage reste 4
        self.assertEqual(self.used(), 4)
        self.limit = 4
        response = self.create()
        self.assertEqual(response.json()['entitlement'], entitlement(4, 4))  # `used` = membres actifs seuls
        self.assertEqual(
            sorted(OrganizationInvitation.objects.values_list('status', flat=True)), ['PENDING'] * len(made),
        )
        listing = self.as_role(OWNER).get(url_invitations(self.org)).json()
        self.assertEqual(listing['count'], 3)


# --- Invité : refus neutre `team_full` --------------------------------------------------------------------------------

class InviteeQuotaTests(QuotaBase):
    def test_invitee_gets_a_neutral_409_without_figures_and_the_invitation_stays_pending(self):
        invitation, token = self.invitation_while_room()
        events = OutboxEvent.objects.count()
        response = self.accept(token)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json(), TEAM_FULL)
        text = response.content.decode().lower()
        self.assertIsNone(re.search(r'\d', text))  # aucun chiffre : ni limite, ni usage
        for word in ('entitlement', 'limit', 'used', 'formule', 'plan', 'deny_'):
            self.assertNotIn(word, text)
        self.assertEqual(self.fresh(invitation).status, OrganizationInvitation.STATUS_PENDING)
        self.assertFalse(Membership.objects.filter(organization=self.org, user=self.invitee).exists())
        self.assertEqual(OutboxEvent.objects.count(), events)
        refused = AuditLog.objects.get(action='INVITATION_REFUSED')
        self.assertEqual(refused.details, f'organization={self.org.pk}; reason=team_quota')
        self.assertEqual((refused.context_type, refused.context_id), (CONTEXT_ORGANIZATION, self.org.pk))
        self.assertEqual((refused.actor, refused.target_id), (self.invitee, invitation.pk))
        self.assertFalse(self.limit_traces().exists())  # trace gestionnaire seulement

    def test_retries_on_a_full_team_leave_one_trace_per_invitation_and_window(self):
        invitation, token = self.invitation_while_room()
        self.limit += 1
        other, other_token = self.make()
        self.limit -= 1
        traces = AuditLog.objects.filter(action='INVITATION_REFUSED', details__endswith='reason=team_quota')
        for _ in range(3):
            self.assertEqual(self.accept(token).json(), TEAM_FULL)  # la réponse ne change pas
        self.assertEqual(traces.get().target_id, invitation.pk)
        self.assertEqual(self.accept(other_token).status_code, 409)  # autre invitation : sa propre trace
        self.assertEqual(
            sorted(traces.values_list('target_id', flat=True)), sorted([invitation.pk, other.pk]),
        )
        cache.clear()  # fenêtre écoulée
        self.assertEqual(self.accept(token).status_code, 409)
        self.assertEqual(traces.filter(target_id=invitation.pk).count(), 2)

    def test_the_window_of_one_reason_does_not_silence_another(self):
        invitation, token = self.invitation_while_room()
        self.assertEqual(self.accept(token).status_code, 409)
        User.objects.filter(pk=self.invitee.pk).update(phone_verified=False)
        unverified = team.login(User.objects.get(pk=self.invitee.pk))
        self.assertDenied(self.accept(token, unverified), 'phone_verification_required', 403)
        reasons = AuditLog.objects.filter(action='INVITATION_REFUSED', target_id=invitation.pk)
        self.assertEqual(
            sorted(entry.details.rsplit('reason=', 1)[1] for entry in reasons), ['phone_unverified', 'team_quota'],
        )

    def test_acceptable_again_after_the_limit_is_raised(self):
        invitation, token = self.invitation_while_room()
        self.assertEqual(self.accept(token).json(), TEAM_FULL)
        self.limit = 5  # achat d'un plan : la limite effective monte aussitôt
        response = self.accept(token)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['status'], 'ACTIVE')
        self.assertEqual(self.fresh(invitation).status, OrganizationInvitation.STATUS_ACCEPTED)
        self.assertEqual(self.used(), 5)

    def test_acceptable_again_after_a_member_leaves(self):
        _, token = self.invitation_while_room()
        self.assertEqual(self.accept(token).status_code, 409)
        self.assertEqual(self.as_role(EDITOR).post(f'{team.ORGS}{self.org.pk}/leave/').status_code, 204)
        self.assertEqual(self.accept(token).status_code, 200)
        self.assertEqual(self.used(), 4)

    def test_former_member_reactivated_by_invitation_counts_as_a_new_one(self):
        Membership.objects.create(
            organization=self.org, user=self.invitee, role=ANALYST, status=Membership.STATUS_REVOKED,
            end_reason=Membership.END_LEFT, ended_at=timezone.now() - timedelta(days=1),
        )
        _, token = self.invitation_while_room()
        self.assertEqual(self.accept(token).json(), TEAM_FULL)
        self.assertEqual(
            Membership.objects.get(organization=self.org, user=self.invitee).status, Membership.STATUS_REVOKED,
        )

    def test_a_refusal_creates_no_notification(self):
        _, token = self.invitation_while_room()
        dispatch_outbox_now()
        before = Notification.objects.count()
        self.accept(token)
        dispatch_outbox_now()
        self.assertEqual(Notification.objects.count(), before)

    def test_the_gateway_body_never_reaches_the_invitee(self):
        """Filet : si le contrôle neutre laissait passer et que l'activation refusait, l'invité reçoit quand même
        `team_full`, jamais le corps chiffré de `EntitlementDenied`."""
        _, token = self.invitation_while_room()
        with mock.patch.object(invitations, 'team_has_room', return_value=True):
            response = self.accept(token)
        self.assertEqual((response.status_code, response.json()), (409, TEAM_FULL))


# --- Ordre : autorisation, puis quota (plan §3, test 7) ----------------------------------------------------------------

class OrderTests(QuotaBase):
    """Équipe pleine dans chaque cas : un acteur sans permission reçoit son refus de permission, jamais
    `DENY_ENTITLEMENT` ; un compte restreint ou une organisation suspendue gardent leur code existant."""

    def code_of_add(self, actor, org=None):
        newcomer = new_user('cible')
        with self.assertRaises(APIException) as raised:
            services.add_member(actor, (org or self.org).pk, newcomer.pk, ANALYST)
        return raised.exception.get_codes()

    def test_add_member(self):
        self.assertEqual(self.code_of_add(self.users[EDITOR]), DENY_PERMISSION)
        self.assertEqual(self.code_of_add(self.users[ANALYST]), DENY_PERMISSION)
        self.assertEqual(self.code_of_add(new_user('dehors')), DENY_RELATION)
        Sanction.objects.create(
            user=self.users[ADMIN], sanction_type=Sanction.TYPE_BANNISSEMENT, reason='T', issued_by=self.owner,
        ).apply()
        self.assertEqual(self.code_of_add(self.users[ADMIN]), DENY_SECURITY)
        set_org_status(self.org.pk, 'SUSPENDED')
        self.assertEqual(self.code_of_add(self.owner), DENY_SECURITY)
        set_org_status(self.org.pk, 'ARCHIVED')
        self.assertEqual(self.code_of_add(self.owner), DENY_OBJECT_STATE)
        self.assertFalse(self.limit_traces().exists())

    def test_create_invitation(self):
        for role in (EDITOR, ANALYST):
            self.assertDenied(self.create(role), DENY_PERMISSION)
        stranger = team.login(team.make_user('etranger'))
        self.assertDenied(stranger.post(url_invitations(self.org), {'role': EDITOR}, format='json'), DENY_RELATION)
        set_org_status(self.org.pk, 'SUSPENDED')
        self.assertDenied(self.create(), DENY_SECURITY)
        set_org_status(self.org.pk, 'ARCHIVED')
        self.assertDenied(self.create(), DENY_OBJECT_STATE)
        set_org_status(self.org.pk, 'ACTIVE')
        Sanction.objects.create(
            user=self.owner, sanction_type=Sanction.TYPE_BANNISSEMENT, reason='T', issued_by=self.users[ADMIN],
        ).apply()
        self.assertDenied(self.create(), DENY_SECURITY)
        self.assertFalse(self.limit_traces().exists())

    def test_admin_confirmation(self):
        self.limit = 5
        invitation, _ = self.awaiting()
        self.limit = 4
        for role in (EDITOR, ANALYST):
            self.assertDenied(self.confirm(role, invitation), DENY_PERMISSION)
        # Administrateur qui n'est ni l'émetteur ni administrateur principal : aucun fondement pour confirmer.
        self.assertDenied(self.confirm(ADMIN, invitation), DENY_PERMISSION)
        self.assertFalse(self.limit_traces().exists())
        self.assertDenied(self.confirm(OWNER, invitation), 'DENY_ENTITLEMENT')

    def test_invitee_keeps_its_own_codes(self):
        invitation, token = self.invitation_while_room()
        User.objects.filter(pk=self.invitee.pk).update(phone_verified=False)
        unverified = team.login(User.objects.get(pk=self.invitee.pk))  # compte relu : `request.user` à jour
        self.assertDenied(self.accept(token, unverified), 'phone_verification_required', 403)
        User.objects.filter(pk=self.invitee.pk).update(phone_verified=True)
        set_org_status(self.org.pk, 'SUSPENDED')
        self.assertDenied(self.accept(token), 'invitation_invalid', 404)
        set_org_status(self.org.pk, 'ACTIVE')
        Sanction.objects.create(
            user=self.invitee, sanction_type=Sanction.TYPE_BANNISSEMENT, reason='T', issued_by=self.owner,
        ).apply()
        self.assertDenied(self.accept(token), DENY_SECURITY)
        self.assertEqual(self.fresh(invitation).status, OrganizationInvitation.STATUS_PENDING)
        self.assertFalse(AuditLog.objects.filter(action='INVITATION_REFUSED', details__contains='team_quota').exists())

    def test_already_member_keeps_its_code(self):
        _, token = self.invitation_while_room()
        member = self.users[EDITOR]
        self.assertDenied(self.accept(token, team.login(member)), 'already_member', 409)


# --- Au-delà de la limite : rien n'est bloqué ni retiré (D4) ------------------------------------------------------------

class NeverBlockedTests(QuotaBase):
    limit = 2  # baisse de plan : 4 membres pour 2 inclus

    def test_role_change_removal_departure_and_invitation_closing_pass_beyond_the_limit(self):
        self.limit = 10
        invitation, token = self.make()
        second, second_token = self.make()
        self.limit = 2
        response = self.as_role(OWNER).patch(
            team.url_member(self.org, self.memberships[EDITOR]), {'role': ANALYST}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.as_role(OWNER).delete(team.url_member(self.org, self.memberships[ANALYST])).status_code, 204)
        self.assertEqual(self.as_role(ADMIN).post(f'{team.ORGS}{self.org.pk}/leave/').status_code, 204)
        self.assertEqual(self.as_role(OWNER).delete(url_invitation(self.org, invitation.pk)).status_code, 204)
        self.assertEqual(self.decline(second_token).status_code, 204)
        self.assertEqual(self.used(), 2)
        self.assertFalse(self.limit_traces().exists())

    def test_ownership_transfer_passes_beyond_the_limit(self):
        nomination = services.create_primary_admin_nomination(
            self.owner, self.org.pk, self.memberships[ADMIN].pk, 'TRANSFER', my_new_role=ADMIN, confirm=True,
            password=team.PASSWORD,
        )
        done = services.accept_primary_admin_nomination(self.users[ADMIN], self.org.pk, nomination.pk, confirm=True)
        self.assertEqual(done.status, 'COMPLETED')
        self.assertEqual((self.role_of(self.memberships[ADMIN]), self.role_of(self.memberships[OWNER])), (OWNER, ADMIN))
        self.assertEqual(self.used(), 4)  # personne n'est retiré

    def test_nothing_is_removed_when_the_limit_drops(self):
        self.assertEqual(self.used(), 4)
        listing = self.as_role(OWNER).get(team.url_members(self.org)).json()
        self.assertEqual(listing['count'], 4)
        self.deny_add()  # seuls les accroissements sont refusés


# --- Journal `ENTITLEMENT_LIMIT_REACHED` (plan §7, test 9) --------------------------------------------------------------

class LimitReachedAuditTests(QuotaBase):
    def test_one_trace_per_window_with_exact_details_and_no_personal_data(self):
        User.objects.filter(pk=self.owner.pk).update(phone=team.SECRET_PHONE, full_name=team.SECRET_NAME)
        self.owner = User.objects.get(pk=self.owner.pk)
        self.deny_add()
        self.deny_add()
        self.assertEqual(self.create().status_code, 403)  # même organisation, même capacité : même fenêtre
        entry = self.limit_traces().get()
        self.assertEqual(entry.details, f'capability={CAP}; limit=4; used=4; operation=add_member')
        self.assertEqual((entry.actor, entry.context_type, entry.context_id), (self.owner, CONTEXT_ORGANIZATION, self.org.pk))
        for personal in (
            team.SECRET_PHONE, team.SECRET_NAME, self.owner.email, str(self.owner.pk), self.org.name,
            str(self.users[ADMIN].pk),
        ):
            self.assertNotIn(personal, entry.details)
        cache.clear()  # fenêtre écoulée
        self.deny_add(actor=self.users[ADMIN])
        self.assertEqual(self.limit_traces().count(), 2)

    def test_the_window_is_per_organization(self):
        other, other_owner, _ = self.fresh_org('Autre équipe pleine')
        for index in range(3):
            self.add(f'autre-{index}', EDITOR, org=other)
        self.deny_add()
        self.deny_add(actor=other_owner, org=other)
        self.assertEqual(
            set(self.limit_traces().values_list('context_id', flat=True)), {self.org.pk, other.pk},
        )

    def test_the_trace_survives_the_cancelled_transaction(self):
        newcomer = team.make_user('annule')
        with self.assertRaises(quotas.EntitlementDenied):
            services.add_member(self.owner, self.org.pk, newcomer.pk, EDITOR)
        # L'écriture est annulée (aucune appartenance) mais la trace, écrite après la sortie du bloc, demeure.
        self.assertFalse(Membership.objects.filter(user=newcomer).exists())
        self.assertTrue(self.limit_traces().exists())

    def test_without_a_limit_nothing_is_refused_nor_traced(self):
        with quota_resolver(None):  # aucune limite (échec ouvert) ; l'interrupteur réel : `RealResolverTests`
            services.add_member(self.owner, self.org.pk, team.make_user('libre').pk, EDITOR)
            self.assertEqual(self.create().status_code, 201)
        self.assertFalse(self.limit_traces().exists())


# --- Résolveur réel de `payments` : socle gratuit semé, interrupteur du back-office --------------------------------------

class RealResolverTests(InvBase):
    quotas_off = False

    def test_free_baseline_applies_and_the_back_office_switch_turns_it_off(self):
        resolved = quotas.get_limit(CONTEXT_ORGANIZATION, self.org.pk, CAP)
        self.assertIsNotNone(resolved)
        self.assertFalse(resolved.unlimited)
        while services.count_active_members(self.org.pk) < resolved.limit:
            self.add('remplissage', MEMBER)
        used = services.count_active_members(self.org.pk)
        newcomer = team.make_user('reel')
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            services.add_member(self.owner, self.org.pk, newcomer.pk, EDITOR)
        body = raised.exception.extra['entitlement']
        self.assertEqual((body['capability'], body['limit'], body['used']), (CAP, resolved.limit, used))
        self.assertEqual(self.create().status_code, 403)
        EntitlementsSettings.objects.update_or_create(
            pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False},
        )
        _, token = self.make()
        self.assertEqual(self.accept(token).status_code, 200)
        services.add_member(self.owner, self.org.pk, newcomer.pk, EDITOR)
        self.assertEqual(services.count_active_members(self.org.pk), used + 2)


# --- Frontières (plan §11, test 10) ---------------------------------------------------------------------------------------

class BoundaryTests(QuotaBase):
    def test_no_quota_helper_receives_a_plan_price_or_entitlement(self):
        forbidden = ('plan', 'price', 'prix', 'entitlement', 'subscription', 'paid', 'tier', 'product')
        for function in (
            organizations.ensure_team_room, organizations.team_has_room, organizations.team_full_error,
            organizations.journal_limit_reached, organizations._activate_membership, services.add_member,
            invitations.create_invitation, invitations.accept_invitation, invitations.confirm_invitation,
        ):
            for name in inspect.signature(function).parameters:
                self.assertFalse(any(word in name.lower() for word in forbidden), (function.__name__, name))

    def test_identity_reads_the_limit_only_through_the_neutral_gateway(self):
        directory = os.path.dirname(os.path.abspath(__file__))
        for name in ('organizations.py', 'invitations.py'):
            with open(os.path.join(directory, name), encoding='utf-8') as handle:
                source = handle.read()
            self.assertIn('from apps.platform_core import quotas', source)
            self.assertNotIn('payments', source)


# --- Concurrence : N acceptations simultanées sur la dernière place (plan §6, §11 test 8) ---------------------------------

class FileDatabaseMixin:
    """Bascule la base de test (SQLite en mémoire, cache partagé) vers une COPIE FICHIER le temps de la classe : seul
    un fichier reproduit le verrouillage réel de SQLite (un écrivain à la fois, attente `OPTIONS.timeout`), même raison
    que `common.tests_c0.LockRowTests`. Une connexion de garde maintient la base mémoire ouverte ; elle est rendue
    intacte à la fin (les vidages de `TransactionTestCase` portent sur la copie)."""

    @classmethod
    def setUpClass(cls):
        connection = connections['default']
        cls._db_settings = connection.settings_dict
        cls._memory_name = cls._db_settings['NAME']
        cls._db_dir = tempfile.mkdtemp(prefix='connecteplus-q3-')
        path = os.path.join(cls._db_dir, 'team-quota.sqlite3')
        cls._keeper = sqlite3.connect(cls._memory_name, uri=True)
        target = sqlite3.connect(path)
        cls._keeper.backup(target)
        target.close()
        cls._db_settings['NAME'] = path
        connection.close()  # NAME désigne déjà le fichier : la connexion à la base mémoire est réellement fermée
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        try:
            super().tearDownClass()
        finally:
            connection = connections['default']
            connection.close()
            cls._db_settings['NAME'] = cls._memory_name
            connection.ensure_connection()  # rattachée à la base mémoire AVANT de lâcher la garde
            cls._keeper.close()
            ContentType.objects.clear_cache()
            shutil.rmtree(cls._db_dir, ignore_errors=True)


class TeamQuotaConcurrencyTests(FileDatabaseMixin, TransactionTestCase):
    WORKERS = 4
    LIMIT = 2  # le propriétaire occupe une place : il en reste une

    def setUp(self):
        self.limit = self.LIMIT
        swap = quota_resolver(
            lambda holder_type, holder_id, capability: quotas.Limit(limit=self.limit) if capability == CAP else None,
        )
        swap.__enter__()
        self.addCleanup(swap.__exit__, None, None, None)
        self.org = Organization.objects.create(name='Équipe en course', org_type='ENTREPRISE')
        owner = team.make_user('course-owner')
        Membership.objects.create(organization=self.org, user=owner, role=OWNER)
        self.invitees, self.tokens, self.invitation_ids = [], [], []
        for index in range(self.WORKERS):
            invitation, token = services.create_invitation(owner, self.org.pk, EDITOR)
            self.invitees.append(team.make_user(f'course-{index}'))
            self.tokens.append(token)
            self.invitation_ids.append(invitation.pk)

    def race(self):
        """Chaque fil accepte SA propre invitation au même instant. SQLite n'admet qu'un écrivain : un fil qui perd la
        course d'écriture reçoit « database is locked » et réessaie (ce que ferait le client) ; seule l'issue métier
        (succès ou refus) est retenue."""
        barrier = threading.Barrier(self.WORKERS)
        outcomes = {}

        def work(index):
            try:
                barrier.wait(timeout=10)
                for _ in range(400):
                    try:
                        outcomes[index] = services.accept_invitation(self.invitees[index], self.tokens[index]).status
                        return
                    except OperationalError as exc:
                        if 'locked' not in str(exc):
                            raise
                        time.sleep(0.02)
                    except APIException as exc:
                        outcomes[index] = exc.get_codes()
                        return
                outcomes[index] = 'still-locked'
            except Exception as exc:  # noqa: BLE001 - remonté par l'assertion
                outcomes[index] = repr(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=work, args=(index,)) for index in range(self.WORKERS)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        self.assertFalse(any(thread.is_alive() for thread in threads), "fils bloqués")
        return sorted(outcomes.values())

    def test_simultaneous_acceptances_of_the_last_seat_give_a_single_success(self):
        self.assertEqual(self.race(), ['ACTIVE'] + ['team_full'] * (self.WORKERS - 1))
        self.assertEqual(services.count_active_members(self.org.pk), self.LIMIT)
        statuses = sorted(OrganizationInvitation.objects.filter(pk__in=self.invitation_ids).values_list(
            'status', flat=True,
        ))
        self.assertEqual(statuses, ['ACCEPTED'] + ['PENDING'] * (self.WORKERS - 1))
        self.assertEqual(AuditLog.objects.filter(
            action='INVITATION_REFUSED', details__endswith='reason=team_quota',
        ).count(), self.WORKERS - 1)

    def test_control_without_a_limit_every_acceptance_succeeds(self):
        """Témoin : sans limite, la même course aboutit pour tous ; les refus du test précédent viennent du quota,
        pas du verrouillage."""
        self.limit = None
        self.assertEqual(self.race(), ['ACTIVE'] * self.WORKERS)
        self.assertEqual(services.count_active_members(self.org.pk), self.WORKERS + 1)

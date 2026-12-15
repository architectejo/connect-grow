"""L1-17-B4 : restauration d'une organisation archivée (ADR 0011 D5, D6 b, §4.6, §5.3, §6.6, §9).

Couvre : enregistrement, préparation des contrôles, décision avec DOUBLE CONTRÔLE (le décideur n'est ni l'enregistreur ni le
préparateur) et conflits d'intérêts refusés et journalisés, revalidation sous verrou, revérification (restriction système
`restoration`, numéro de contact remis à non vérifié, gouvernance), `ERASED` impossible, retrait, expiration par la
commande `process_organization_lifecycle`, levée limitée du groupe « Vérification », rôles, notifications, audit et
événements sans donnée personnelle, administration.
"""
import io
import json
import uuid
from datetime import timedelta

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.contexts import DENY_PERMISSION, DENY_RELATION
from apps.common.exception_handler import CodedAPIException
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import capabilities, restoration, services
from .models import (
    ContactPoint, IdentitySettings, Membership, Organization, OrganizationLifecycleTransition,
    KycDocument, OrganizationRestorationRequest, OrganizationRestriction, User,
)
from .testing import make_archived, make_suspended
from .tests_organizations import ANALYST, TeamTestBase

SECRET_NAME = 'Sentinelle-Restauration-Ysolde'
SECRET_NOTE = 'note-interne-sentinelle-7731'
SECRET_REF = 'DOSSIER-SENTINELLE-5512'
ORG_NUMBER = '+243893333333'

Request = OrganizationRestorationRequest


class RestorationBase(TeamTestBase):
    def setUp(self):
        super().setUp()
        call_command('setup_roles', verbosity=0)
        Organization.objects.filter(pk=self.org.pk).update(name=SECRET_NAME)
        make_archived(self.fresh())
        self.verifier = self.staff('verif', 'Vérification')
        self.verifier2 = self.staff('verif2', 'Vérification')
        self.deciding = self.staff('decide', 'Administrateur')
        self.deciding2 = self.staff('decide2', 'Administrateur')
        self.requester = User.objects.create_user(
            email='demandeur@example.com', password='x', full_name='Demandeur', phone_verified=True,
        )

    def staff(self, label, group):
        user = User.objects.create_user(email=f'{label}@example.com', password='x', full_name=f'Personnel {label}', is_staff=True)
        user.groups.add(Group.objects.get(name=group))
        return User.objects.get(pk=user.pk)

    def fresh(self):
        return Organization.objects.get(pk=self.org.pk)

    def record(self, staff=None, requester='default', ground='archiving_error', **extra):
        requester = self.requester if requester == 'default' else requester
        return services.record_restoration_request(
            staff or self.verifier, self.org.pk, requester.pk if requester else None, ground, **extra,
        )

    def ready(self, staff=None, reverification=True, record_by=None):
        """Demande enregistrée puis prête pour décision (préparée par `staff`)."""
        request = self.record(record_by)
        return services.complete_restoration_checks(
            staff or self.verifier2, request.pk, {name: True for name in restoration.CHECK_NAMES}, reverification,
            None if reverification else 'Identité déjà établie par le dossier de vérification.',
        )

    def approve(self, request, staff=None):
        return services.decide_restoration(staff or self.deciding, request.pk, 'APPROVE', 'restored')

    def audit(self, action):
        return AuditLog.objects.filter(action=action)

    def events(self, event_type, change=None):
        rows = OutboxEvent.objects.filter(event_type=event_type)
        return [row for row in rows if change is None or row.payload.get('change') == change]

    def assertCoded(self, code, func, *args, **kwargs):
        with self.assertRaises(CodedAPIException) as caught:
            func(*args, **kwargs)
        self.assertEqual(caught.exception.get_codes(), code)
        return caught.exception


class RecordTests(RestorationBase):
    def test_record_creates_an_open_request_with_audit_and_event(self):
        request = self.record(support_case_ref=SECRET_REF, internal_note=SECRET_NOTE)
        self.assertEqual(request.status, 'OPEN')
        self.assertEqual((request.channel, request.ground, request.archived_reason), ('SUPPORT', 'archiving_error', 'staff_decision'))
        self.assertEqual((request.recorded_by, request.requester, request.prepared_by), (self.verifier, self.requester, None))
        self.assertTrue(request.reverification_required)
        self.assertFalse(any(getattr(request, field) for field in Request.CHECK_FIELDS))
        entry = self.audit('ORG_RESTORATION_REQUESTED').get()
        self.assertEqual((entry.actor, entry.target_id), (self.verifier, request.pk))
        self.assertEqual(len(self.events('identity.organization_restoration_changed', 'recorded')), 1)
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_requester_is_optional(self):
        self.assertIsNone(self.record(requester=None).requester)

    def test_permission_is_required(self):
        outsider_staff = User.objects.create_user(email='plain@example.com', password='x', full_name='Sans droit', is_staff=True)
        for user in (self.owner, self.outsider, outsider_staff, self.deciding):
            with self.subTest(user=user.email):
                self.assertDenied(
                    DENY_PERMISSION, services.record_restoration_request, user, self.org.pk, None, 'archiving_error',
                )
        self.assertFalse(Request.objects.exists())

    def test_superuser_needs_the_verification_group(self):
        boss = User.objects.create_superuser(email='boss@example.com', password='x', full_name='Chef')
        self.assertDenied(DENY_PERMISSION, services.record_restoration_request, boss, self.org.pk, None, 'other')
        boss.groups.add(Group.objects.get(name='Vérification'))
        boss = User.objects.get(pk=boss.pk)
        self.assertEqual(services.record_restoration_request(boss, self.org.pk, None, 'other').status, 'OPEN')

    def test_invalid_data(self):
        with self.assertRaises(ValidationError):
            self.record(ground='fantaisiste')
        with self.assertRaises(ValidationError):
            self.record(support_case_ref='x' * 65)
        with self.assertRaises(ValidationError):
            self.record(internal_note='x' * 2001)
        with self.assertRaises(ValidationError):
            services.record_restoration_request(self.verifier, self.org.pk, uuid.uuid4(), 'other')
        self.assertFalse(Request.objects.exists())

    def test_unknown_organization(self):
        self.assertDenied(
            DENY_RELATION, services.record_restoration_request, self.verifier, uuid.uuid4(), None, 'other',
        )

    def test_only_an_archived_organization_can_be_restored(self):
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ACTIVE')
        self.assertCoded('restoration_not_applicable', self.record)
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ERASED')
        self.assertCoded('restoration_impossible', self.record)
        self.assertFalse(Request.objects.exists())

    def test_a_single_open_request_per_organization(self):
        first = self.record()
        self.assertCoded('restoration_already_open', self.record)
        services.cancel_restoration_request(self.verifier, first.pk)
        self.assertEqual(self.record().status, 'OPEN')  # une fois close, une nouvelle demande est possible

    def test_interest_conflicts_are_refused_and_traced(self):
        former = self.staff('ancien', 'Vérification')
        Membership.objects.create(organization=self.org, user=former, role=ANALYST, status='REVOKED')
        creator = self.staff('createur', 'Vérification')
        Organization.objects.filter(pk=self.org.pk).update(created_by=creator)
        for staff in (former, creator):
            with self.subTest(staff=staff.email):
                self.assertBusiness('interest_conflict', services.record_restoration_request, staff, self.org.pk, None, 'other')
        # La personne qui enregistre est elle-même la demandeuse.
        self.assertBusiness(
            'interest_conflict', services.record_restoration_request, self.verifier, self.org.pk, self.verifier.pk, 'other',
        )
        self.assertEqual(self.audit('ORG_RESTORATION_DENIED').count(), 3)
        self.assertFalse(Request.objects.exists())


class PrepareTests(RestorationBase):
    def checks(self, **overrides):
        return {**{name: True for name in restoration.CHECK_NAMES}, **overrides}

    def test_all_four_checks_make_the_request_ready(self):
        request = self.record()
        prepared = services.complete_restoration_checks(self.verifier2, request.pk, self.checks(), True)
        self.assertEqual((prepared.status, prepared.prepared_by), ('READY_FOR_DECISION', self.verifier2))
        self.assertIsNotNone(prepared.prepared_at)
        self.assertTrue(all(getattr(prepared, field) for field in Request.CHECK_FIELDS))
        self.assertEqual(self.audit('ORG_RESTORATION_PREPARED').get().actor, self.verifier2)
        self.assertEqual(len(self.events('identity.organization_restoration_changed', 'ready')), 1)

    def test_partial_checks_keep_the_request_open_and_can_be_completed_later(self):
        request = self.record()
        prepared = services.complete_restoration_checks(
            self.verifier2, request.pk, {'data_available': True, 'organization_identity': True}, True,
        )
        self.assertEqual((prepared.status, prepared.prepared_by), ('OPEN', None))
        self.assertEqual((prepared.check_data_available, prepared.check_representative_authority), (True, False))
        self.assertEqual(self.events('identity.organization_restoration_changed', 'ready'), [])
        prepared = services.complete_restoration_checks(
            self.verifier2, request.pk, {'representative_authority': True, 'restrictions_reviewed': True}, True,
        )
        self.assertEqual(prepared.status, 'READY_FOR_DECISION')

    def test_unchecking_a_check_puts_the_request_back_to_open(self):
        request = self.record()
        services.complete_restoration_checks(self.verifier2, request.pk, self.checks(), True)
        reopened = services.complete_restoration_checks(self.verifier2, request.pk, {'restrictions_reviewed': False}, True)
        self.assertEqual((reopened.status, reopened.prepared_by), ('OPEN', None))

    def test_reverification_can_only_be_waived_with_a_reason(self):
        request = self.record()
        with self.assertRaises(ValidationError) as caught:
            services.complete_restoration_checks(self.verifier2, request.pk, self.checks(), False)
        self.assertIn('internal_note', caught.exception.detail)
        waived = services.complete_restoration_checks(self.verifier2, request.pk, self.checks(), False, 'Dossier déjà vérifié.')
        self.assertFalse(waived.reverification_required)

    def test_invalid_checks(self):
        request = self.record()
        for checks in ({}, None, {'inconnu': True}, {'data_available': 'oui'}, [True]):
            with self.subTest(checks=checks), self.assertRaises(ValidationError):
                services.complete_restoration_checks(self.verifier2, request.pk, checks, True)
        with self.assertRaises(ValidationError):
            services.complete_restoration_checks(self.verifier2, request.pk, self.checks(), 'oui')
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'OPEN')

    def test_permission_conflict_and_unknown_request(self):
        request = self.record()
        for user in (self.owner, self.deciding):  # l'Administrateur décide, il ne prépare pas
            self.assertDenied(DENY_PERMISSION, services.complete_restoration_checks, user, request.pk, self.checks(), True)
        former = self.staff('ancien2', 'Vérification')
        Membership.objects.create(organization=self.org, user=former, role=ANALYST, status='REVOKED')
        self.assertBusiness('interest_conflict', services.complete_restoration_checks, former, request.pk, self.checks(), True)
        # Le demandeur, devenu membre du personnel, ne prépare pas sa propre demande.
        self.requester.is_staff = True
        self.requester.save()
        self.requester.groups.add(Group.objects.get(name='Vérification'))
        self.assertBusiness(
            'interest_conflict', services.complete_restoration_checks, User.objects.get(pk=self.requester.pk), request.pk,
            self.checks(), True,
        )
        self.assertCoded('restoration_not_found', services.complete_restoration_checks, self.verifier2, uuid.uuid4(), self.checks(), True)
        self.assertCoded('restoration_not_found', services.complete_restoration_checks, self.verifier2, 'pas-un-uuid', self.checks(), True)

    def test_a_closed_or_expired_request_cannot_be_prepared(self):
        request = self.record()
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=31))
        self.assertCoded('restoration_request_not_pending', services.complete_restoration_checks, self.verifier2, request.pk, self.checks(), True)
        closed = self.record_after_cancel()
        self.assertCoded('restoration_request_not_pending', services.complete_restoration_checks, self.verifier2, closed.pk, self.checks(), True)

    def record_after_cancel(self):
        Request.objects.all().delete()
        request = self.record()
        services.cancel_restoration_request(self.verifier, request.pk)
        return Request.objects.get(pk=request.pk)

    def test_organization_no_longer_archived_voids_the_request(self):
        request = self.record()
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ACTIVE')
        self.assertCoded('restoration_not_applicable', services.complete_restoration_checks, self.verifier2, request.pk, self.checks(), True)
        voided = Request.objects.get(pk=request.pk)
        self.assertEqual((voided.status, voided.decision_reason), ('VOID', 'organization_unavailable'))
        self.assertEqual(len(self.events('identity.organization_restoration_changed', 'voided')), 1)


class DecideTests(RestorationBase):
    def test_approve_restores_the_same_organization_with_reverification(self):
        ContactPoint.objects.create(organization=self.org, phone=ORG_NUMBER, is_verified=True, verified_at=timezone.now())
        request = self.ready()
        result = self.approve(request)
        self.assertEqual((result.status, result.decided_by, result.decision_reason), ('COMPLETED', self.deciding, 'restored'))
        org = self.fresh()
        self.assertEqual((org.pk, org.lifecycle_status, org.lifecycle_reason), (self.org.pk, 'ACTIVE', 'restored'))
        self.assertEqual(services.lifecycle_origin(org.lifecycle_reason), 'CONNECTE_PLUS')
        # Revérification : restriction système de masquage, jamais levée par la restauration.
        restriction = OrganizationRestriction.objects.get(organization=org, source_type='restoration')
        self.assertEqual(
            (restriction.measure, restriction.category.code, restriction.status, restriction.source_id, restriction.imposed_by),
            ('PUBLIC_VISIBILITY_HIDDEN', 'verification_identity', 'ACTIVE', request.pk, None),
        )
        self.assertTrue(org.public_visibility_blocked)
        self.assertIn('PUBLIC_VISIBILITY_HIDDEN', org.active_restriction_measures)
        contact = ContactPoint.objects.get(organization=org)
        self.assertEqual((contact.is_verified, contact.verified_at), (False, None))
        # Historique, audit, événements.
        transition = OrganizationLifecycleTransition.objects.filter(organization=org, reason='restored').get()
        self.assertEqual((transition.from_status, transition.to_status, transition.actor, transition.request_id),
                         ('ARCHIVED', 'ACTIVE', self.deciding, request.pk))
        entry = self.audit('ORG_RESTORED').get()
        self.assertEqual((entry.actor, entry.target_id), (self.deciding, org.pk))
        self.assertIn(f'request={request.pk}', entry.details)
        payload = self.events('identity.organization_lifecycle_changed')[-1].payload
        self.assertEqual((payload['from_status'], payload['to_status'], payload['reason'], payload['request_id']),
                         ('ARCHIVED', 'ACTIVE', 'restored', str(request.pk)))
        completed = self.events('identity.organization_restoration_changed', 'completed')[0].payload
        self.assertEqual((completed['reverification_required'], completed['requester_id']), (True, str(self.requester.pk)))

    def test_reverification_resets_validated_pieces_but_not_without_it(self):
        valid = KycDocument.objects.create(
            organization=self.org, uploaded_by=self.requester, document_type=KycDocument.DOC_RCCM,
            status=KycDocument.STATUS_VALIDE,
        )
        self.approve(self.ready())
        valid.refresh_from_db()
        self.assertEqual(valid.status, KycDocument.STATUS_REFUSE)
        self.assertEqual(self.audit('KYC_REVOKED').filter(details__contains='reason=restoration').count(), 1)

    def test_pieces_are_kept_when_reverification_is_waived(self):
        valid = KycDocument.objects.create(
            organization=self.org, uploaded_by=self.requester, document_type=KycDocument.DOC_RCCM,
            status=KycDocument.STATUS_VALIDE,
        )
        self.approve(self.ready(reverification=False))
        valid.refresh_from_db()
        self.assertEqual(valid.status, KycDocument.STATUS_VALIDE)

    def test_every_successive_preparer_is_excluded_from_the_decision(self):
        both = self.staff('deux-roles2', 'Administrateur')
        both.user_permissions.add(*Permission.objects.filter(codename='prepare_organizationrestorationrequest'))
        both = User.objects.get(pk=both.pk)
        request = self.record()
        checks = {n: True for n in restoration.CHECK_NAMES}
        services.complete_restoration_checks(both, request.pk, checks, True)
        # Une autre personne reprend la préparation : `prepared_by` change, `both` reste exclu.
        services.complete_restoration_checks(self.verifier2, request.pk, {'data_available': False}, True)
        services.complete_restoration_checks(self.verifier2, request.pk, checks, True)
        self.assertEqual(Request.objects.get(pk=request.pk).prepared_by, self.verifier2)
        self.assertCoded('four_eyes_required', services.decide_restoration, both, request.pk, 'REJECT', 'other')

    def test_approve_without_reverification_adds_no_restriction_and_keeps_the_contact(self):
        ContactPoint.objects.create(organization=self.org, phone=ORG_NUMBER, is_verified=True, verified_at=timezone.now())
        self.approve(self.ready(reverification=False))
        org = self.fresh()
        self.assertEqual(org.lifecycle_status, 'ACTIVE')
        self.assertFalse(OrganizationRestriction.objects.filter(organization=org).exists())
        self.assertFalse(org.public_visibility_blocked)
        self.assertTrue(ContactPoint.objects.get(organization=org).is_verified)

    def test_existing_restrictions_are_not_lifted(self):
        suspension = make_suspended(self.fresh())
        targeted = make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        self.approve(self.ready())
        for restriction in (suspension, targeted):
            restriction.refresh_from_db()
            self.assertEqual(restriction.status, 'ACTIVE')
        org = self.fresh()
        self.assertEqual(org.lifecycle_status, 'ACTIVE')
        self.assertTrue(services.get_restriction_summary(org)['suspended'])  # indépendants (règle 8)

    def test_the_decision_reverifies_governance(self):
        Membership.objects.filter(organization=self.org).update(status='REVOKED')
        long_ago = timezone.now() - timedelta(days=400)
        Organization.objects.filter(pk=self.org.pk).update(primary_admin_state='MISSING', primary_admin_missing_since=long_ago)
        IdentitySettings.objects.update_or_create(pk=IdentitySettings.get_solo().pk, defaults={'orphan_archive_after_days': 30})
        self.approve(self.ready())
        org = self.fresh()
        self.assertEqual((org.lifecycle_status, org.primary_admin_state), ('ACTIVE', 'MISSING'))
        self.assertGreater(org.primary_admin_missing_since, long_ago + timedelta(days=399))
        # La commande ne la réarchive pas aussitôt : le délai repart de la restauration.
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.orphans_archived, 0)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')

    def test_double_control_the_recorder_and_the_preparer_cannot_decide(self):
        both = self.staff('deux-roles', 'Administrateur')
        both.user_permissions.add(*Permission.objects.filter(codename='prepare_organizationrestorationrequest'))
        both = User.objects.get(pk=both.pk)
        # Enregistrée par `both` : il ne peut pas décider.
        request = services.record_restoration_request(both, self.org.pk, self.requester.pk, 'other')
        services.complete_restoration_checks(self.verifier2, request.pk, {n: True for n in restoration.CHECK_NAMES}, True)
        self.assertCoded('four_eyes_required', services.decide_restoration, both, request.pk, 'APPROVE', 'restored')
        # Préparée par `both` : il ne peut pas décider non plus.
        Request.objects.all().delete()
        request = self.record()
        services.complete_restoration_checks(both, request.pk, {n: True for n in restoration.CHECK_NAMES}, True)
        self.assertCoded('four_eyes_required', services.decide_restoration, both, request.pk, 'REJECT', 'other')
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'READY_FOR_DECISION')
        self.assertEqual(self.audit('ORG_RESTORATION_DENIED').filter(details__contains='reason=four_eyes_required').count(), 2)
        # Une autre personne décide.
        self.assertEqual(self.approve(request).status, 'COMPLETED')

    def test_double_control_is_checked_again_under_the_lock(self):
        request = self.ready()
        known = Request.objects.get(pk=request.pk)
        original = restoration._violates_four_eyes
        calls = []

        def violates_only_under_lock(staff, row):
            calls.append(1)
            return len(calls) > 1  # absent au premier contrôle, présent sous verrou (préparation concurrente)

        restoration._violates_four_eyes = violates_only_under_lock
        try:
            self.assertCoded('four_eyes_required', services.decide_restoration, self.deciding, known.pk, 'APPROVE', 'restored')
        finally:
            restoration._violates_four_eyes = original
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        self.assertEqual(self.audit('ORG_RESTORATION_DENIED').count(), 1)

    def test_interest_conflict_is_refused_and_traced(self):
        request = self.ready()
        former = self.staff('ancien3', 'Administrateur')
        Membership.objects.create(organization=self.org, user=former, role=ANALYST, status='REVOKED')
        self.assertBusiness('interest_conflict', services.decide_restoration, former, request.pk, 'APPROVE', 'restored')
        creator = self.staff('createur2', 'Administrateur')
        Organization.objects.filter(pk=self.org.pk).update(created_by=creator)
        self.assertBusiness('interest_conflict', services.decide_restoration, creator, request.pk, 'APPROVE', 'restored')
        # Le demandeur lui-même, s'il est du personnel.
        self.requester.is_staff = True
        self.requester.save()
        self.requester.groups.add(Group.objects.get(name='Administrateur'))
        self.assertBusiness(
            'interest_conflict', services.decide_restoration, User.objects.get(pk=self.requester.pk), request.pk, 'APPROVE', 'restored',
        )
        self.assertEqual(self.audit('ORG_RESTORATION_DENIED').filter(details__contains='reason=interest_conflict').count(), 3)
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_only_the_decision_permission_decides(self):
        request = self.ready()
        for user in (self.owner, self.verifier, self.requester):
            with self.subTest(user=user.email):
                self.assertDenied(DENY_PERMISSION, services.decide_restoration, user, request.pk, 'APPROVE', 'restored')
        boss = User.objects.create_superuser(email='boss2@example.com', password='x', full_name='Chef')
        self.assertDenied(DENY_PERMISSION, services.decide_restoration, boss, request.pk, 'APPROVE', 'restored')
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_invalid_decision_data(self):
        request = self.ready()
        for decision, reason in (('PEUT-ETRE', 'other'), ('REJECT', ''), ('REJECT', 'restored'), ('REJECT', 'fantaisiste'),
                                 ('APPROVE', 'other')):
            with self.subTest(decision=decision, reason=reason), self.assertRaises(ValidationError):
                services.decide_restoration(self.deciding, request.pk, decision, reason)
        self.assertCoded('restoration_not_found', services.decide_restoration, self.deciding, uuid.uuid4(), 'APPROVE', 'restored')

    def test_an_open_request_cannot_be_approved_but_can_be_rejected(self):
        request = self.record()
        self.assertCoded('restoration_checks_incomplete', services.decide_restoration, self.deciding, request.pk, 'APPROVE', 'restored')
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        rejected = services.decide_restoration(self.deciding, request.pk, 'REJECT', 'authority_not_established')
        self.assertEqual((rejected.status, rejected.decision_reason, rejected.decided_by), ('REJECTED', 'authority_not_established', self.deciding))

    def test_checks_that_are_no_longer_true_block_the_approval(self):
        request = self.ready()
        Request.objects.filter(pk=request.pk).update(check_restrictions_reviewed=False)
        self.assertCoded('restoration_checks_incomplete', services.decide_restoration, self.deciding, request.pk, 'APPROVE', 'restored')
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_reject_leaves_the_organization_archived_and_audits(self):
        request = self.ready()
        rejected = services.decide_restoration(self.deciding, request.pk, 'REJECT', 'data_unavailable')
        self.assertEqual(rejected.status, 'REJECTED')
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        self.assertFalse(OrganizationRestriction.objects.filter(organization=self.org).exists())
        self.assertIn('decision_reason=data_unavailable', self.audit('ORG_RESTORATION_REJECTED').get().details)
        self.assertEqual(len(self.events('identity.organization_restoration_changed', 'rejected')), 1)

    def test_a_decided_request_cannot_be_decided_again(self):
        request = self.ready()
        self.approve(request)
        self.assertCoded('restoration_request_not_pending', services.decide_restoration, self.deciding2, request.pk, 'REJECT', 'other')
        self.assertCoded('restoration_request_not_pending', self.approve, request, self.deciding2)
        self.assertEqual(self.audit('ORG_RESTORED').count(), 1)
        self.assertEqual(OrganizationRestriction.objects.filter(organization=self.org).count(), 1)

    def test_expired_request_is_not_decided(self):
        request = self.ready()
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=45))
        self.assertCoded('restoration_request_not_pending', self.approve, request)
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_erased_organization_cannot_be_restored(self):
        request = self.ready()
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ERASED')
        self.assertCoded('restoration_impossible', self.approve, request)
        voided = Request.objects.get(pk=request.pk)
        self.assertEqual((voided.status, voided.decision_reason), ('VOID', 'organization_unavailable'))
        self.assertEqual(self.fresh().lifecycle_status, 'ERASED')

    def test_organization_no_longer_archived_voids_the_request(self):
        request = self.ready()
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ACTIVE')
        self.assertCoded('restoration_not_applicable', self.approve, request)
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'VOID')
        self.assertFalse(OrganizationRestriction.objects.filter(organization=self.org).exists())

    def test_a_failure_leaves_nothing_behind(self):
        """Atomicité : si la transition échoue, ni restriction, ni contact modifié, ni demande close."""
        ContactPoint.objects.create(organization=self.org, phone=ORG_NUMBER, is_verified=True)
        request = self.ready()
        original = restoration.lifecycle_ops._transition

        def failing(*args, **kwargs):
            raise RuntimeError('panne simulée')

        restoration.lifecycle_ops._transition = failing
        try:
            with self.assertRaises(RuntimeError):
                self.approve(request)
        finally:
            restoration.lifecycle_ops._transition = original
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'READY_FOR_DECISION')
        self.assertFalse(OrganizationRestriction.objects.filter(organization=self.org).exists())
        self.assertTrue(ContactPoint.objects.get(organization=self.org).is_verified)
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')


class CancelTests(RestorationBase):
    def test_cancel(self):
        request = self.ready()
        cancelled = services.cancel_restoration_request(self.verifier, request.pk)
        self.assertEqual(cancelled.status, 'CANCELLED')
        self.assertEqual(self.audit('ORG_RESTORATION_CANCELLED').get().actor, self.verifier)
        self.assertEqual(len(self.events('identity.organization_restoration_changed', 'cancelled')), 1)
        self.assertCoded('restoration_request_not_pending', services.cancel_restoration_request, self.verifier, request.pk)
        self.assertCoded('restoration_request_not_pending', self.approve, request)

    def test_cancel_needs_permission_and_refuses_conflicts(self):
        request = self.record()
        self.assertDenied(DENY_PERMISSION, services.cancel_restoration_request, self.deciding, request.pk)
        self.assertDenied(DENY_PERMISSION, services.cancel_restoration_request, self.owner, request.pk)
        former = self.staff('ancien4', 'Vérification')
        Membership.objects.create(organization=self.org, user=former, role=ANALYST, status='REVOKED')
        self.assertBusiness('interest_conflict', services.cancel_restoration_request, former, request.pk)
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'OPEN')


class ExpirationTests(RestorationBase):
    def run_command(self):
        out = io.StringIO()
        call_command('process_organization_lifecycle', stdout=out)
        return out.getvalue()

    def age(self, request, days):
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=days))

    def test_due_requests_are_voided_by_the_command(self):
        old_open = self.record()
        self.age(old_open, 31)
        output = self.run_command()
        self.assertIn('1 demande(s) de restauration classée(s) sans suite', output)
        voided = Request.objects.get(pk=old_open.pk)
        self.assertEqual((voided.status, voided.decision_reason), ('VOID', 'expired'))
        entry = self.audit('ORG_RESTORATION_VOIDED').get()
        self.assertIsNone(entry.actor)
        self.assertIn('reason=expired', entry.details)
        self.assertEqual(len(self.events('identity.organization_restoration_changed', 'voided')), 1)
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        # Idempotente ; une nouvelle demande est de nouveau possible.
        self.assertIn('0 demande(s) de restauration', self.run_command())
        self.assertEqual(self.record().status, 'OPEN')

    def test_ready_requests_expire_too_and_fresh_ones_do_not(self):
        ready = self.ready()
        self.age(ready, 40)
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.restorations_voided, 1)
        self.assertEqual(Request.objects.get(pk=ready.pk).status, 'VOID')
        fresh = self.record()
        self.age(fresh, 29)
        self.assertEqual(services.process_organization_lifecycle().restorations_voided, 0)
        self.assertEqual(Request.objects.get(pk=fresh.pk).status, 'OPEN')

    def test_the_duration_is_a_setting(self):
        row = IdentitySettings.get_solo()
        row.restoration_request_ttl_days = 10
        row.save()
        request = self.record()
        self.age(request, 11)
        self.assertEqual(services.process_organization_lifecycle().restorations_voided, 1)
        for bad in (6, 366):
            row.restoration_request_ttl_days = bad
            with self.assertRaises(Exception):
                row.full_clean()
        self.assertEqual(IdentitySettings._meta.get_field('restoration_request_ttl_days').default, 30)

    def test_a_request_whose_organization_is_no_longer_archived_is_voided(self):
        request = self.record()
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ERASED')
        self.assertEqual(services.process_organization_lifecycle().restorations_voided, 1)
        voided = Request.objects.get(pk=request.pk)
        self.assertEqual((voided.status, voided.decision_reason), ('VOID', 'organization_unavailable'))

    def test_closed_requests_are_left_alone(self):
        request = self.record()
        services.cancel_restoration_request(self.verifier, request.pk)
        self.age(request, 100)
        self.assertEqual(services.process_organization_lifecycle().restorations_voided, 0)
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'CANCELLED')


class LiftScopeTests(RestorationBase):
    def restoration_restriction(self):
        self.approve(self.ready())
        return OrganizationRestriction.objects.get(organization=self.org, source_type='restoration')

    def test_verification_staff_lifts_only_the_reverification_restriction(self):
        restriction = self.restoration_restriction()
        other = make_suspended(self.fresh(), measure='CONTACT_BLOCK', category_code='verification_identity')
        self.assertDenied(DENY_PERMISSION, services.lift_restriction, self.verifier, other.pk, 'resolved')
        other.refresh_from_db()
        self.assertEqual(other.status, 'ACTIVE')
        lifted = services.lift_restriction(self.verifier2, restriction.pk, 'reverification_done')
        self.assertEqual((lifted.status, lifted.lift_reason, lifted.lifted_by), ('LIFTED', 'reverification_done', self.verifier2))
        self.assertFalse(self.fresh().public_visibility_blocked)
        self.assertEqual(self.audit('ORG_RESTRICTION_LIFTED').get().actor, self.verifier2)

    def test_a_restoration_restriction_of_another_category_is_out_of_scope(self):
        self.restoration_restriction()
        other = OrganizationRestriction.objects.get(organization=self.org)
        OrganizationRestriction.objects.filter(pk=other.pk).update(category=self.other_category())
        self.assertDenied(DENY_PERMISSION, services.lift_restriction, self.verifier, other.pk, 'resolved')

    def other_category(self):
        from .models import RestrictionCategory

        return RestrictionCategory.objects.get(code='other')

    def test_the_administrator_group_and_direct_holders_keep_their_scope(self):
        other = make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        self.assertEqual(services.lift_restriction(self.deciding, other.pk, 'resolved').status, 'LIFTED')
        direct = User.objects.create_user(email='direct@example.com', password='x', full_name='Direct', is_staff=True)
        direct.user_permissions.add(*Permission.objects.filter(codename='lift_organizationrestriction'))
        direct = User.objects.get(pk=direct.pk)
        again = make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        self.assertEqual(services.lift_restriction(direct, again.pk, 'resolved').status, 'LIFTED')

    def test_a_staff_member_in_both_groups_is_not_scoped(self):
        both = self.staff('deux-groupes', 'Vérification')
        both.groups.add(Group.objects.get(name='Administrateur'))
        both = User.objects.get(pk=both.pk)
        self.assertFalse(services.is_lift_scoped(both))
        self.assertTrue(services.is_lift_scoped(self.verifier))
        other = make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        self.assertEqual(services.lift_restriction(both, other.pk, 'resolved').status, 'LIFTED')


class RolesTests(RestorationBase):
    def codenames(self, group):
        return set(Group.objects.get(name=group).permissions.values_list('codename', flat=True))

    def test_permissions_are_split_between_the_groups(self):
        verification, administrator = self.codenames('Vérification'), self.codenames('Administrateur')
        self.assertIn('prepare_organizationrestorationrequest', verification)
        self.assertNotIn('decide_organizationrestorationrequest', verification)
        self.assertIn('lift_organizationrestriction', verification)
        self.assertNotIn('impose_organizationrestriction', verification)
        self.assertIn('decide_organizationrestorationrequest', administrator)
        self.assertNotIn('prepare_organizationrestorationrequest', administrator)
        self.assertEqual(self.codenames('Modérateur') & {
            'prepare_organizationrestorationrequest', 'decide_organizationrestorationrequest',
        }, set())


class PrivacyTests(RestorationBase):
    def test_audit_and_events_carry_no_personal_or_internal_data(self):
        request = self.record(support_case_ref=SECRET_REF, internal_note=SECRET_NOTE)
        services.complete_restoration_checks(
            self.verifier2, request.pk, {n: True for n in restoration.CHECK_NAMES}, True, SECRET_NOTE,
        )
        self.approve(request)
        other = self.record_second()
        services.decide_restoration(self.deciding, other.pk, 'REJECT', 'other')
        dump = json.dumps(
            [[row.action, row.details] for row in AuditLog.objects.all()]
            + [[row.event_type, row.payload] for row in OutboxEvent.objects.all()],
            ensure_ascii=False,
        )
        for secret in (SECRET_NAME, SECRET_NOTE, SECRET_REF, 'demandeur@example.com', 'Demandeur', 'verif@example.com'):
            self.assertNotIn(secret, dump)

    def record_second(self):
        Organization.objects.filter(pk=self.org.pk).update(lifecycle_status='ARCHIVED')
        return self.record()


class NotificationTests(RestorationBase):
    def setUp(self):
        super().setUp()
        dispatch_outbox_now()
        Notification.objects.all().delete()  # notifications de mise en place (ajouts de membres, archivage)

    def titles(self, user):
        """Textes de restauration seulement (la restriction de revérification a sa propre notification, d'un autre sujet)."""
        return [
            content for content in Notification.objects.filter(user=user).values_list('content', flat=True)
            if 'restaur' in content
        ]

    def test_completed_notifies_administrators_and_the_requester(self):
        self.approve(self.ready())
        dispatch_outbox_now()
        expected = f"« {SECRET_NAME} » a été restaurée. Elle redeviendra publique après vérification."
        for user in (self.owner, self.admin, self.requester):
            with self.subTest(user=user.email):
                self.assertEqual(self.titles(user), [expected])
        for user in (self.editor, self.analyst, self.outsider, self.verifier, self.deciding):
            with self.subTest(user=user.email):
                self.assertEqual(self.titles(user), [])

    def test_completed_without_reverification_has_the_short_text(self):
        self.approve(self.ready(reverification=False))
        dispatch_outbox_now()
        self.assertEqual(self.titles(self.owner), [f"« {SECRET_NAME} » a été restaurée."])

    def test_a_requester_who_is_an_administrator_is_notified_once(self):
        request = services.record_restoration_request(self.verifier, self.org.pk, self.admin.pk, 'other')
        services.complete_restoration_checks(self.verifier2, request.pk, {n: True for n in restoration.CHECK_NAMES}, True)
        self.approve(request)
        dispatch_outbox_now()
        self.assertEqual(len(self.titles(self.admin)), 1)

    def test_rejected_notifies_the_requester_only(self):
        request = self.ready()
        services.decide_restoration(self.deciding, request.pk, 'REJECT', 'restriction_prevents')
        dispatch_outbox_now()
        self.assertEqual(self.titles(self.requester), [f"Votre demande de restauration de « {SECRET_NAME} » n'a pas été acceptée."])
        for user in (self.owner, self.admin):
            self.assertEqual(self.titles(user), [])

    def test_the_reverification_restriction_is_announced_to_administrators_with_the_neutral_restriction_text(self):
        self.approve(self.ready())
        dispatch_outbox_now()
        contents = list(Notification.objects.filter(user=self.owner).values_list('content', flat=True))
        self.assertIn(f"Une restriction s'applique à « {SECRET_NAME} ». Consultez le détail et l'action requise.", contents)
        self.assertEqual(len(contents), 2)

    def test_other_changes_notify_nobody(self):
        request = self.ready()
        services.cancel_restoration_request(self.verifier, request.pk)
        self.age_and_void()
        dispatch_outbox_now()
        self.assertFalse(Notification.objects.exists())

    def age_and_void(self):
        request = self.record()
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=60))
        services.process_organization_lifecycle()

    def test_the_restoration_does_not_announce_an_archive_or_a_reactivation(self):
        self.approve(self.ready(reverification=False))
        dispatch_outbox_now()
        self.assertEqual(Notification.objects.filter(user=self.owner).count(), 1)  # sans revérification : rien d'autre


class AdminTests(RestorationBase):
    def post(self, user, url, action, **data):
        self.client.force_login(user)
        return self.client.post(url, {'action': action, 'apply': '1', **data})

    def test_record_prepare_and_decide_through_the_admin(self):
        organization_url = '/admin/identity/organization/'
        request_url = '/admin/identity/organizationrestorationrequest/'
        response = self.post(
            self.verifier, organization_url, 'request_restoration_selected', _selected_action=[str(self.org.pk)],
            ground='technical_error', support_case_ref='REF-1', requester_id=str(self.requester.pk),
        )
        self.assertEqual(response.status_code, 302)
        request = Request.objects.get()
        self.assertEqual((request.recorded_by, request.ground), (self.verifier, 'technical_error'))
        # Préparation par la même équipe (autre compte), puis décision de l'Administrateur.
        self.post(
            self.verifier2, request_url, 'prepare_selected', _selected_action=[str(request.pk)], data_available='on',
            organization_identity='on', representative_authority='on', restrictions_reviewed='on',
            reverification_required='on',
        )
        self.assertEqual(Request.objects.get().status, 'READY_FOR_DECISION')
        # Le Vérificateur ne décide pas ; l'enregistreur non plus.
        self.post(self.verifier2, request_url, 'approve_selected', _selected_action=[str(request.pk)])
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')
        response = self.post(self.deciding, request_url, 'approve_selected', _selected_action=[str(request.pk)])
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.fresh().lifecycle_status, 'ACTIVE')
        self.assertEqual(Request.objects.get().status, 'COMPLETED')

    def test_the_actions_are_hidden_from_users_without_the_permission(self):
        request = self.ready()
        self.post(self.owner, '/admin/identity/organizationrestorationrequest/', 'approve_selected', _selected_action=[str(request.pk)])
        self.post(self.deciding, '/admin/identity/organizationrestorationrequest/', 'cancel_selected', _selected_action=[str(request.pk)])
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'READY_FOR_DECISION')
        self.assertEqual(self.fresh().lifecycle_status, 'ARCHIVED')

    def test_the_reject_action_and_conflicting_requests_are_filtered(self):
        request = self.ready()
        self.post(self.deciding, '/admin/identity/organizationrestorationrequest/', 'reject_selected',
                  _selected_action=[str(request.pk)], decision_reason='other')
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'REJECTED')

    def test_verification_staff_only_see_the_reverification_restrictions(self):
        self.approve(self.ready())
        make_suspended(self.fresh(), measure='CONTACT_BLOCK')
        self.client.force_login(self.verifier)
        response = self.client.get('/admin/identity/organizationrestriction/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['cl'].result_list), 1)
        self.client.force_login(self.deciding)
        self.assertEqual(len(self.client.get('/admin/identity/organizationrestriction/').context['cl'].result_list), 2)

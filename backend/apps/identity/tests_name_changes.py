"""L1-20-B5 : changement de nom d'une organisation (ADR 0011 D9, §4.7, §5.4, §6.7 ; Q1, Q35 ; contrat L1-17 §4).

Couvre : `legal_name` et historique (`FREE_EDIT`), verrou étendu et nouveau message, demande (statut initial, instantanés,
ressaisie, invariants), pièces rattachées exclues des badges et du verrou, revue par le groupe « Vérification » (double
contrôle, conflit d'intérêts, revalidation), réévaluation des badges, annulation, expiration, effets du cycle de vie,
notifications, audit et événements sans nom, rôles et capacités, API, administration, migration (retour arrière).
"""
import json
from datetime import timedelta

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.common.contexts import DENY_OBJECT_STATE, DENY_PERMISSION, DENY_RELATION, DENY_RESTRICTION, DENY_SECURITY
from apps.common.exception_handler import CodedAPIException
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import capabilities, name_changes, services
from .models import (
    IdentitySettings, KycDocument, Membership, Organization, OrganizationNameChangeRequest, OrganizationNameHistory, User,
)
from .testing import make_closing, make_suspended
from .tests_organizations import ADMIN, EDITOR, OWNER, make_user
from .tests_verification import ARRETE, PNG, RCCM, VerificationBase, upload

Request = OrganizationNameChangeRequest
OLD_NAME = 'Atelier Test'
SECRET_DISPLAY = 'Sentinelle-Nouveau-Nom-4417'
SECRET_LEGAL = 'Sentinelle-Denomination-9023 SARL'
SECRET_OLD_LEGAL = 'Sentinelle-Ancienne-Denomination-5518 SARL'
SECRET_NOTE = 'note-sentinelle-demandeur-2290'
EVENT = 'identity.organization_name_change_changed'


class NameChangeBase(VerificationBase):
    def setUp(self):
        super().setUp()
        call_command('setup_roles', verbosity=0)
        self.verifier = self.staff('verif', 'Vérification')
        self.verifier2 = self.staff('verif2', 'Vérification')
        self.api = APIClient()

    def staff(self, label, group):
        user = User.objects.create_user(email=f'{label}@example.com', password='x', full_name=f'Personnel {label}', is_staff=True)
        user.groups.add(Group.objects.get(name=group))
        return User.objects.get(pk=user.pk)

    def fresh(self):
        return Organization.objects.get(pk=self.org.pk)

    def lock(self, status=KycDocument.STATUS_VALIDE):
        """Nom verrouillé par un badge : une pièce ordinaire validée (ou en attente)."""
        return self.make_doc(RCCM, status=status)

    def ask(self, actor=None, change_type='LEGAL_NAME_CHANGE', display='', legal=SECRET_LEGAL, reason='legal_rename',
            note='', password='x', confirm=True):
        return services.create_name_change_request(
            actor or self.owner, self.org.pk, change_type, display, legal, reason, note, confirm, password,
        )

    def attach(self, request, document_type=RCCM, validated=False, by=None):
        """Dépose une pièce rattachée par le service de dépôt ; la valide si demandé."""
        document = services.submit_kyb_document(
            self.owner, self.org.pk, document_type, upload(), name_change_request_id=str(request.pk),
        )
        self.addCleanup(self._remove_file, document.pk)
        if validated:
            services.decide_kyc_document(document.pk, by or self.verifier2, 'VALIDE', '')
        return document

    def ready(self, change_type='LEGAL_NAME_CHANGE', **kwargs):
        """Verrou, demande, une pièce rattachée validée par `verifier2` (examen prêt, décideur : `verifier`)."""
        self.lock()
        request = self.ask(change_type=change_type, **kwargs)
        self.attach(request, validated=True)
        return Request.objects.get(pk=request.pk)

    def approve(self, request, staff=None):
        return services.review_name_change_request(staff or self.verifier, request.pk, 'APPROVE')

    def audit(self, action):
        return AuditLog.objects.filter(action=action)

    def events(self, change=None):
        rows = OutboxEvent.objects.filter(event_type=EVENT)
        return [row for row in rows if change is None or row.payload.get('change') == change]

    def assertCoded(self, code, func, *args, **kwargs):
        with self.assertRaises(CodedAPIException) as caught:
            func(*args, **kwargs)
        self.assertEqual(caught.exception.get_codes(), code)
        return caught.exception

    def assertFieldError(self, field, code, func, *args, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            func(*args, **kwargs)
        self.assertEqual(caught.exception.get_codes()[field][0], code)


# --- Modèle, réglages, capacité ----------------------------------------------------------------------------------

class SettingsAndModelTests(NameChangeBase):
    def test_settings_defaults_and_bounds(self):
        row = IdentitySettings.get_solo()
        self.assertTrue(row.display_name_change_requires_document)
        self.assertEqual(row.name_change_request_ttl_days, 60)
        row.name_change_request_ttl_days = 7
        row.full_clean()
        for bad in (6, 366):
            row.name_change_request_ttl_days = bad
            with self.assertRaises(Exception):
                row.full_clean()

    def test_the_proof_type_is_known_but_never_a_requirement(self):
        self.assertIn('NAME_CHANGE_PROOF', dict(KycDocument.DOC_TYPE_CHOICES))
        self.assertNotIn('NAME_CHANGE_PROOF', dict(KycDocument.REQUIREMENT_TYPE_CHOICES))
        self.assertLessEqual(len('NAME_CHANGE_PROOF'), KycDocument._meta.get_field('document_type').max_length)

    def test_name_history_is_append_only(self):
        entry = OrganizationNameHistory.objects.create(organization=self.org, change_type='FREE_EDIT')
        entry.new_display_name = 'Autre'
        from django.core.exceptions import ValidationError as DjangoValidationError

        with self.assertRaises(DjangoValidationError):
            entry.save()

    def test_the_capability_belongs_to_owner_and_admin_only(self):
        for role in capabilities.ROLES:
            with self.subTest(role=role):
                self.assertEqual(
                    capabilities.role_has_capability(role, 'org.request_name_change'), role in (OWNER, ADMIN),
                )
        self.assertIn('org.request_name_change', capabilities.UNRESTRICTABLE_CAPABILITIES)


# --- `PATCH` : legal_name, historique, verrou étendu -------------------------------------------------------------

class UpdateOrganizationTests(NameChangeBase):
    def test_an_unlocked_rename_writes_the_history_and_an_audit_without_names(self):
        services.update_organization(self.owner, self.org.pk, name=SECRET_DISPLAY, legal_name=SECRET_LEGAL)
        organization = self.fresh()
        self.assertEqual((organization.name, organization.legal_name), (SECRET_DISPLAY, SECRET_LEGAL))
        entry = OrganizationNameHistory.objects.get()
        self.assertEqual(
            (entry.change_type, entry.old_display_name, entry.new_display_name, entry.old_legal_name, entry.new_legal_name,
             entry.applied_by, entry.request),
            ('FREE_EDIT', OLD_NAME, SECRET_DISPLAY, '', SECRET_LEGAL, self.owner, None),
        )
        log = self.audit('ORG_NAME_CHANGED').get()
        self.assertIn('change_type=FREE_EDIT', log.details)
        for sentinel in (SECRET_DISPLAY, SECRET_LEGAL, OLD_NAME):
            self.assertNotIn(sentinel, log.details)
            self.assertNotIn(sentinel, self.audit('ORG_UPDATED').get().details)
        event = OutboxEvent.objects.filter(event_type='identity.organization_updated').latest('created_at')
        self.assertEqual(sorted(event.payload['fields']), ['legal_name', 'name'])
        self.assertNotIn(SECRET_LEGAL, json.dumps(event.payload))

    def test_an_edit_that_changes_no_name_writes_no_history(self):
        services.update_organization(self.owner, self.org.pk, description='Texte', name=OLD_NAME, legal_name='')
        self.assertFalse(OrganizationNameHistory.objects.exists())
        self.assertFalse(self.audit('ORG_NAME_CHANGED').exists())

    def test_the_legal_name_is_normalized_and_validated_like_the_name(self):
        services.update_organization(self.owner, self.org.pk, legal_name='  Atelier   SARL ')
        self.assertEqual(self.fresh().legal_name, 'Atelier SARL')
        services.update_organization(self.owner, self.org.pk, legal_name='')
        self.assertEqual(self.fresh().legal_name, '')
        for bad in ('x', 'y' * 256, 'Atel‮ier', 'Аtelier Latin'):  # trop court, trop long, direction, mélange d'écritures
            with self.subTest(bad=bad):
                self.assertFieldError('legal_name', 'invalid_name', services.update_organization, self.owner, self.org.pk, legal_name=bad)

    def test_a_validated_piece_locks_both_names_with_the_new_message(self):
        self.lock()
        for field, value in (('name', 'Autre nom'), ('legal_name', 'Autre SARL')):
            with self.subTest(field=field):
                error = self.assertCoded(
                    'name_locked_by_verification', services.update_organization, self.owner, self.org.pk, **{field: value},
                )
                self.assertEqual(
                    str(error.detail), "Le nom est verrouillé depuis la vérification. Faites une demande de modification du nom.",
                )
        self.assertFalse(OrganizationNameHistory.objects.exists())
        services.update_organization(self.owner, self.org.pk, name=OLD_NAME, legal_name='', description='Autre texte')  # inchangé

    def test_a_piece_under_review_locks_too(self):
        self.lock(KycDocument.STATUS_EN_ATTENTE)
        self.assertCoded('name_locked_by_verification', services.update_organization, self.owner, self.org.pk, legal_name='X SARL')

    def test_an_open_request_keeps_the_name_locked_even_without_pieces(self):
        self.lock()
        request = self.ask()
        KycDocument.objects.all().delete()
        self.assertTrue(services.is_name_locked(self.fresh()))
        self.assertCoded('name_locked_by_verification', services.update_organization, self.owner, self.org.pk, name='Autre nom')
        services.cancel_name_change_request(self.owner, self.org.pk, request.pk)
        self.assertFalse(services.is_name_locked(self.fresh()))

    def test_pieces_attached_to_a_request_do_not_lock_the_name(self):
        self.lock()
        request = self.ask()
        KycDocument.objects.exclude(name_change_request=request).delete()
        self.attach(request)
        services.cancel_name_change_request(self.owner, self.org.pk, request.pk)  # demande close : la pièce reste rattachée
        self.assertFalse(services.is_name_locked(self.fresh()))
        services.update_organization(self.owner, self.org.pk, name='Nom libre')

    def test_a_refused_piece_does_not_lock(self):
        self.make_doc(RCCM, status=KycDocument.STATUS_REFUSE)
        self.assertFalse(services.is_name_locked(self.fresh()))


# --- Création ---------------------------------------------------------------------------------------------------

class CreateRequestTests(NameChangeBase):
    def setUp(self):
        super().setUp()
        self.lock()

    def test_a_legal_name_request_starts_waiting_for_documents(self):
        services.update_organization(self.owner, self.org.pk, description='x')
        request = self.ask(display=SECRET_DISPLAY, note=SECRET_NOTE)
        self.assertEqual(request.status, 'DOCUMENTS_REQUIRED')
        self.assertEqual(
            (request.current_display_name, request.current_legal_name, request.proposed_display_name,
             request.proposed_legal_name, request.reason_code, request.requester_note, request.requested_by),
            (OLD_NAME, '', SECRET_DISPLAY, SECRET_LEGAL, 'legal_rename', SECRET_NOTE, self.owner),
        )
        self.assertEqual(self.audit('ORG_NAME_CHANGE_REQUESTED').count(), 1)
        self.assertEqual(len(self.events('requested')), 1)
        self.assertEqual(self.fresh().name, OLD_NAME)  # le nom public reste l'ancien jusqu'à la décision

    def test_the_initial_status_follows_the_type_and_the_setting(self):
        typo = self.ask(change_type='TYPO_CORRECTION', display='Atelier Tset', legal='', reason='typo')
        self.assertEqual(typo.status, 'PENDING_REVIEW')
        services.cancel_name_change_request(self.owner, self.org.pk, typo.pk)
        display = self.ask(change_type='DISPLAY_NAME_CHANGE', display='Nouvelle Enseigne', legal='', reason='rebranding')
        self.assertEqual(display.status, 'DOCUMENTS_REQUIRED')
        services.cancel_name_change_request(self.owner, self.org.pk, display.pk)
        IdentitySettings.objects.update(display_name_change_requires_document=False)
        self.assertEqual(
            self.ask(change_type='DISPLAY_NAME_CHANGE', display='Nouvelle Enseigne', legal='', reason='rebranding').status,
            'PENDING_REVIEW',
        )

    def test_an_administrator_may_ask_and_other_roles_may_not(self):
        self.assertEqual(self.ask(actor=self.admin).requested_by, self.admin)
        services.cancel_name_change_request(self.admin, self.org.pk, Request.objects.get().pk)
        for user in (self.editor, self.analyst):
            with self.subTest(user=user.email):
                with self.assertRaises(Exception) as caught:
                    self.ask(actor=user)
                self.assertEqual(caught.exception.get_codes(), DENY_PERMISSION)
        with self.assertRaises(Exception) as caught:
            self.ask(actor=self.outsider)
        self.assertEqual(caught.exception.get_codes(), DENY_RELATION)

    def test_it_is_allowed_under_a_profile_edit_block_and_refused_under_full_suspension_and_closure(self):
        restriction = make_suspended(self.fresh(), capabilities.MEASURE_PROFILE_EDIT_BLOCK)
        request = self.ask()
        self.assertEqual(request.status, 'DOCUMENTS_REQUIRED')
        services.cancel_name_change_request(self.owner, self.org.pk, request.pk)
        restriction.delete()
        suspension = make_suspended(self.fresh())
        with self.assertRaises(Exception) as caught:
            self.ask()
        self.assertEqual(caught.exception.get_codes(), DENY_SECURITY)
        suspension.delete()
        Organization.objects.filter(pk=self.org.pk).update(active_restriction_measures='')
        make_closing(self.fresh())
        with self.assertRaises(Exception) as caught:
            self.ask()
        self.assertEqual(caught.exception.get_codes(), DENY_OBJECT_STATE)

    def test_invalid_input_is_refused_and_nothing_is_written(self):
        self.assertFieldError('change_type', 'invalid_choice', self.ask, change_type='AUTRE')
        self.assertFieldError('reason_code', 'invalid_choice', self.ask, reason='inconnu')
        self.assertFieldError('proposed_legal_name', 'invalid_name', self.ask, legal='Atel‮ier')
        self.assertFieldError('proposed_legal_name', 'invalid_name', self.ask, legal='y' * 256)
        self.assertFieldError('proposed_display_name', 'invalid_name', self.ask, display='​Atelier', legal='Nouvelle SARL')
        self.assertFieldError('proposed_legal_name', 'nothing_to_change', self.ask, legal='')
        self.assertFieldError('proposed_display_name', 'nothing_to_change', self.ask, change_type='DISPLAY_NAME_CHANGE', display=OLD_NAME, legal='')
        self.assertFieldError(
            'proposed_display_name', 'nothing_to_change', self.ask, change_type='TYPO_CORRECTION', display='', legal='',
        )
        self.assertFieldError('proposed_legal_name', 'not_applicable', self.ask, change_type='TYPO_CORRECTION', display='Atelier Tset')
        self.assertFieldError('note', 'max_length', self.ask, note='n' * 501)
        self.assertFieldError('confirm', 'confirmation_required', self.ask, confirm=False)
        self.assertFalse(Request.objects.exists())

    def test_the_same_legal_name_is_nothing_to_change(self):
        Organization.objects.filter(pk=self.org.pk).update(legal_name=SECRET_LEGAL)
        self.assertFieldError('proposed_legal_name', 'nothing_to_change', self.ask, legal=SECRET_LEGAL)

    def test_a_wrong_password_is_refused_audited_and_writes_nothing(self):
        self.assertCoded('reauthentication_failed', self.ask, password='faux')
        self.assertCoded('password_required', self.ask, password='')
        self.assertFalse(Request.objects.exists())
        log = self.audit('ORG_SENSITIVE_REAUTH_FAILED').get()
        self.assertIn('action=request_name_change', log.details)

    def test_the_name_must_be_locked(self):
        KycDocument.objects.all().delete()
        self.assertCoded('name_change_not_required', self.ask)
        self.assertFalse(Request.objects.exists())

    def test_only_one_request_may_be_open(self):
        self.ask()
        self.assertCoded('name_change_already_open', self.ask, actor=self.admin)
        self.assertEqual(Request.objects.count(), 1)

    def test_a_request_can_follow_a_closed_one(self):
        first = self.ask()
        services.cancel_name_change_request(self.owner, self.org.pk, first.pk)
        self.assertEqual(self.ask().status, 'DOCUMENTS_REQUIRED')

    def test_the_snapshots_do_not_follow_the_organization_afterwards(self):
        request = self.ask()
        Organization.objects.filter(pk=self.org.pk).update(name='Autre')
        request.refresh_from_db()
        self.assertEqual(request.current_display_name, OLD_NAME)


# --- Pièces rattachées -------------------------------------------------------------------------------------------

class AttachedDocumentTests(NameChangeBase):
    def setUp(self):
        super().setUp()
        self.lock()
        self.request = self.ask()

    def post(self, document_type=RCCM, request_id='default', user=None, org=None):
        self.api.force_authenticate(user or self.owner)
        data = {'document_type': document_type, 'file': upload()}
        request_id = str(self.request.pk) if request_id == 'default' else request_id
        if request_id is not None:
            data['name_change_request_id'] = request_id
        response = self.api.post(reverse('organization_kyc_documents', args=[(org or self.org).pk]), data, format='multipart')
        if response.status_code == 201:
            self.addCleanup(self._remove_file, response.data['id'])
        return response

    def test_the_first_attached_piece_moves_the_request_to_review(self):
        for document_type in ('NAME_CHANGE_PROOF', RCCM, ARRETE):
            with self.subTest(document_type=document_type):
                Request.objects.filter(pk=self.request.pk).update(status='DOCUMENTS_REQUIRED')
                response = self.post(document_type)
                self.assertEqual(response.status_code, 201, response.data)
                self.assertEqual(Request.objects.get(pk=self.request.pk).status, 'PENDING_REVIEW')
                self.assertEqual(KycDocument.objects.get(pk=response.data['id']).name_change_request_id, self.request.pk)
        self.assertEqual(len(self.events('ready')), 3)

    def test_a_second_piece_keeps_the_request_in_review_without_a_new_event(self):
        self.post(RCCM)
        self.post('NAME_CHANGE_PROOF')
        self.assertEqual(len(self.events('ready')), 1)

    def test_a_piece_of_the_same_type_replaces_only_a_piece_of_the_same_request(self):
        first = self.post(RCCM).data['id']
        second = self.post(RCCM).data['id']
        self.assertFalse(KycDocument.objects.filter(pk=first).exists())
        self.assertTrue(KycDocument.objects.filter(pk=second).exists())
        self.assertTrue(KycDocument.objects.filter(organization=self.org, name_change_request__isnull=True, status='VALIDE').exists())

    def test_an_ordinary_piece_never_replaces_or_counts_with_an_attached_one(self):
        attached = self.post(RCCM).data['id']
        KycDocument.objects.filter(name_change_request__isnull=True).delete()
        ordinary = services.submit_kyb_document(self.owner, self.org.pk, RCCM, upload())
        self.addCleanup(self._remove_file, ordinary.pk)
        self.assertTrue(KycDocument.objects.filter(pk=attached).exists())
        self.assertIsNone(ordinary.name_change_request_id)

    def test_wrong_inputs(self):
        response = self.post('ID_NATIONALE')
        self.assertEqual((response.status_code, 'document_type' in response.data), (400, True))
        self.assertEqual(self.post(RCCM, request_id='n-importe-quoi').status_code, 404)
        self.assertEqual(self.post(RCCM, request_id='00000000-0000-4000-8000-000000000000').status_code, 404)
        response = self.post(RCCM, request_id='00000000-0000-4000-8000-000000000000')
        self.assertEqual(response.data['code'], 'name_change_request_not_found')

    def test_a_request_of_another_organization_is_not_found(self):
        other = services.create_organization(self.admin, 'Autre Atelier', 'ENTREPRISE')
        response = self.post(RCCM, org=other, user=self.admin)
        self.assertEqual((response.status_code, response.data['code']), (404, 'name_change_request_not_found'))

    def test_a_closed_request_refuses_pieces(self):
        services.cancel_name_change_request(self.owner, self.org.pk, self.request.pk)
        response = self.post(RCCM)
        self.assertEqual((response.status_code, response.data['code']), (409, 'name_change_not_open'))

    def test_the_proof_type_is_refused_outside_a_request(self):
        response = self.post('NAME_CHANGE_PROOF', request_id=None)
        self.assertEqual(response.status_code, 400)
        self.assertIn('document_type', response.data)

    def test_roles_without_the_submit_capability_are_refused(self):
        for user in (self.editor, self.analyst):
            with self.subTest(user=user.email):
                self.assertEqual(self.post(RCCM, user=user).status_code, 403)

    def test_an_attached_validated_piece_is_never_a_badge_before_completion(self):
        KycDocument.objects.filter(name_change_request__isnull=True).delete()
        self.attach(self.request, RCCM, validated=True)
        self.assertEqual(self.claims(), [])
        summary = services.get_verification_summaries([self.org.pk])[self.org.pk]
        self.assertFalse(summary['summary']['complete'])
        state = services.get_internal_verification(self.fresh())
        self.assertEqual({item['state'] for item in state['required']}, {'NONE'})

    def test_a_proof_never_counts_as_a_badge_even_when_the_request_completes(self):
        proof = self.attach(self.request, 'NAME_CHANGE_PROOF', validated=True)
        self.approve(Request.objects.get(pk=self.request.pk))
        self.assertEqual(KycDocument.objects.get(pk=proof.pk).status, 'VALIDE')
        self.assertEqual(self.claims(), [])
        self.assertFalse(KycDocument.objects.filter(KycDocument.counting_q(), pk=proof.pk).exists())

    def test_the_directory_filters_ignore_attached_pieces(self):
        from .organization_reads import public_organizations_queryset

        KycDocument.objects.filter(name_change_request__isnull=True).delete()
        self.attach(self.request, RCCM, validated=True)
        led = Membership.objects.filter(organization=self.org, role=OWNER).exists()
        self.assertTrue(led)
        self.assertFalse(public_organizations_queryset({'claim': 'RCCM_VERIFIED'}).filter(pk=self.org.pk).exists())


# --- Revue ------------------------------------------------------------------------------------------------------

class ReviewTests(NameChangeBase):
    def test_approval_applies_the_names_and_writes_the_history(self):
        self.ready(display=SECRET_DISPLAY, note=SECRET_NOTE)
        request = Request.objects.get()
        done = self.approve(request)
        organization = self.fresh()
        self.assertEqual((done.status, done.decision_reason, done.reviewed_by), ('COMPLETED', 'approved', self.verifier))
        self.assertIsNotNone(done.applied_at)
        self.assertEqual((organization.name, organization.legal_name), (SECRET_DISPLAY, SECRET_LEGAL))
        entry = OrganizationNameHistory.objects.get()
        self.assertEqual(
            (entry.change_type, entry.old_display_name, entry.new_display_name, entry.old_legal_name, entry.new_legal_name,
             entry.request, entry.applied_by),
            ('LEGAL_NAME_CHANGE', OLD_NAME, SECRET_DISPLAY, '', SECRET_LEGAL, request, self.verifier),
        )
        self.assertEqual(self.audit('ORG_NAME_CHANGED').count(), 1)
        self.assertEqual(len(self.events('completed')), 1)
        updated = OutboxEvent.objects.filter(event_type='identity.organization_updated').latest('created_at')
        self.assertEqual(sorted(updated.payload['fields']), ['legal_name', 'name'])

    def test_a_legal_name_change_alone_keeps_the_display_name(self):
        self.ready()
        self.approve(Request.objects.get())
        organization = self.fresh()
        self.assertEqual((organization.name, organization.legal_name), (OLD_NAME, SECRET_LEGAL))

    def test_approval_needs_a_validated_attached_piece_for_a_legal_name(self):
        self.lock()
        request = self.ask()
        self.assertCoded('name_change_not_ready', self.approve, request)  # encore en attente de pièces
        document = self.attach(request)  # en attente d'examen : la demande passe à l'examen
        self.assertCoded('name_change_documents_missing', self.approve, request)
        services.decide_kyc_document(document.pk, self.verifier2, 'REFUSE', 'Illisible')
        self.assertCoded('name_change_documents_missing', self.approve, request)
        self.assertEqual(Request.objects.get().status, 'PENDING_REVIEW')
        self.assertEqual(self.fresh().legal_name, '')

    def test_a_display_name_needs_a_piece_only_when_the_setting_says_so(self):
        self.lock()
        IdentitySettings.objects.update(display_name_change_requires_document=False)
        request = self.ask(change_type='DISPLAY_NAME_CHANGE', display='Nouvelle Enseigne', legal='', reason='rebranding')
        self.assertEqual(self.approve(request).status, 'COMPLETED')
        self.assertEqual(self.fresh().name, 'Nouvelle Enseigne')
        IdentitySettings.objects.update(display_name_change_requires_document=True)
        self.assertFalse(services.is_name_locked(self.fresh()))  # l'ancienne pièce est refusée : plus de badge, nom libre
        self.make_doc(RCCM, status=KycDocument.STATUS_VALIDE)
        second = self.ask(change_type='DISPLAY_NAME_CHANGE', display='Encore Une', legal='', reason='rebranding')
        self.assertCoded('name_change_not_ready', self.approve, second)

    def test_a_typo_correction_needs_no_piece_and_keeps_the_verification(self):
        document = self.lock()
        request = self.ask(change_type='TYPO_CORRECTION', display='Atelier Tset', legal='', reason='typo')
        self.assertEqual(request.status, 'PENDING_REVIEW')
        done = self.approve(request)
        self.assertEqual(done.status, 'COMPLETED')
        self.assertEqual(self.fresh().name, 'Atelier Tset')
        self.assertEqual(KycDocument.objects.get(pk=document.pk).status, 'VALIDE')
        self.assertEqual(self.audit('ORG_NAME_CHANGED').get().details.count('verifications_reset=0'), 1)

    def test_the_old_verification_is_never_kept_for_the_new_name(self):
        old_valid = self.lock()
        old_pending = self.make_doc('ID_NATIONALE', status=KycDocument.STATUS_EN_ATTENTE)
        old_refused = self.make_doc('PIECE_GERANT', status=KycDocument.STATUS_REFUSE)
        self.assertEqual([c['code'] for c in self.claims()], ['RCCM_VERIFIED'])
        request = self.ask()
        proof = self.attach(request, 'NAME_CHANGE_PROOF', validated=True)
        new_rccm = self.attach(request, RCCM, validated=True)
        self.assertEqual([c['code'] for c in self.claims()], ['RCCM_VERIFIED'])  # l'ancienne pièce compte encore avant la décision
        done = self.approve(Request.objects.get(pk=request.pk))
        self.assertEqual(done.status, 'COMPLETED')
        statuses = {pk: KycDocument.objects.get(pk=pk).status for pk in (old_valid.pk, old_pending.pk, old_refused.pk, proof.pk, new_rccm.pk)}
        self.assertEqual(statuses[old_valid.pk], 'REFUSE')
        self.assertEqual(statuses[old_pending.pk], 'REFUSE')
        self.assertEqual(statuses[old_refused.pk], 'REFUSE')
        self.assertEqual((statuses[proof.pk], statuses[new_rccm.pk]), ('VALIDE', 'VALIDE'))
        self.assertEqual(KycDocument.objects.get(pk=old_valid.pk).rejection_reason, name_changes.REVOKED_PIECE_REASON)
        # Seule la pièce déposée avec la demande compte désormais ; l'ancien claim n'est pas hérité.
        claims = self.claims()
        self.assertEqual([c['code'] for c in claims], ['RCCM_VERIFIED'])
        self.assertEqual(claims[0]['verified_at'], KycDocument.objects.get(pk=new_rccm.pk).reviewed_at)
        self.assertEqual(self.audit('KYC_REVOKED').count(), 2)
        self.assertTrue(self.audit('ORG_NAME_CHANGED').get().details.endswith('verifications_reset=2'))

    def test_without_a_new_piece_the_organization_loses_the_badge(self):
        self.lock()
        request = self.ask(change_type='DISPLAY_NAME_CHANGE', display='Nouvelle Enseigne', legal='', reason='rebranding')
        self.attach(request, 'NAME_CHANGE_PROOF', validated=True)
        self.approve(Request.objects.get(pk=request.pk))
        self.assertEqual(self.claims(), [])
        self.assertFalse(services.is_name_locked(self.fresh()))  # plus de badge : le nom est libre

    def test_double_control_the_person_who_validated_a_piece_cannot_approve(self):
        self.lock()
        request = self.ask()
        self.attach(request, validated=True, by=self.verifier)
        self.assertCoded('four_eyes_required', self.approve, request, self.verifier)
        self.assertEqual(self.audit('ORG_NAME_CHANGE_DENIED').count(), 1)
        self.assertIn('reason=four_eyes_required', self.audit('ORG_NAME_CHANGE_DENIED').get().details)
        self.assertEqual(self.approve(request, self.verifier2).status, 'COMPLETED')

    def test_interest_conflicts_are_refused_and_audited(self):
        self.lock()
        request = self.ask()
        self.attach(request, validated=True)
        for label, setup in (
            ('membre', lambda user: Membership.objects.create(organization=self.org, user=user, role=EDITOR)),
            ('ancien membre', lambda user: Membership.objects.create(organization=self.org, user=user, role=EDITOR, status='REMOVED')),
            ('créateur', lambda user: Organization.objects.filter(pk=self.org.pk).update(created_by=user)),
        ):
            with self.subTest(label=label):
                staff = self.staff(f'conflit-{label[:3]}', 'Vérification')
                setup(staff)
                self.assertCoded('interest_conflict', self.approve, request, staff)
                self.assertCoded('interest_conflict', services.review_name_change_request, staff, request.pk, 'REJECT', 'other')
        self.assertEqual(Request.objects.get().status, 'PENDING_REVIEW')
        self.assertEqual(self.audit('ORG_NAME_CHANGE_DENIED').count(), 6)

    def test_only_the_verification_group_decides(self):
        self.lock()
        request = self.ask()
        self.attach(request, validated=True)
        plain = User.objects.create_user(email='plain@example.com', password='x', full_name='Sans droit', is_staff=True)
        admin_group = self.staff('adm', 'Administrateur')
        moderator = self.staff('modo', 'Modérateur')
        superuser = User.objects.create_user(
            email='root@example.com', password='x', full_name='Root', is_staff=True, is_superuser=True,
        )
        for user in (self.owner, self.admin, plain, admin_group, moderator, superuser):
            with self.subTest(user=user.email):
                with self.assertRaises(Exception) as caught:
                    self.approve(request, user)
                self.assertEqual(caught.exception.get_codes(), DENY_PERMISSION)
        superuser.groups.add(Group.objects.get(name='Vérification'))
        self.assertEqual(self.approve(request, User.objects.get(pk=superuser.pk)).status, 'COMPLETED')

    def test_documents_required_sends_the_request_back_and_a_new_piece_reopens_the_review(self):
        self.lock()
        request = self.ask()
        self.attach(request)
        done = services.review_name_change_request(self.verifier, request.pk, 'DOCUMENTS_REQUIRED')
        self.assertEqual((done.status, done.decision_reason), ('DOCUMENTS_REQUIRED', 'documents_insufficient'))
        self.assertEqual(len(self.events('documents_required')), 1)
        self.assertCoded('name_change_not_ready', services.review_name_change_request, self.verifier, request.pk, 'DOCUMENTS_REQUIRED')
        self.attach(request, 'NAME_CHANGE_PROOF')
        self.assertEqual(Request.objects.get().status, 'PENDING_REVIEW')

    def test_rejection(self):
        self.lock()
        request = self.ask()
        for reason in (None, 'approved', 'inconnu'):
            self.assertFieldError('decision_reason', 'invalid_choice', services.review_name_change_request, self.verifier, request.pk, 'REJECT', reason)
        self.assertFieldError('decision', 'invalid_choice', services.review_name_change_request, self.verifier, request.pk, 'AUTRE')
        done = services.review_name_change_request(self.verifier, request.pk, 'REJECT', 'new_entity_required')
        self.assertEqual((done.status, done.decision_reason), ('REJECTED', 'new_entity_required'))
        self.assertEqual(self.fresh().name, OLD_NAME)
        self.assertFalse(OrganizationNameHistory.objects.exists())
        self.assertCoded('name_change_not_open', services.review_name_change_request, self.verifier, request.pk, 'REJECT', 'other')
        self.assertEqual(len(self.events('rejected')), 1)

    def test_a_closed_or_unknown_request_cannot_be_decided(self):
        self.lock()
        request = self.ask()
        services.cancel_name_change_request(self.owner, self.org.pk, request.pk)
        self.assertCoded('name_change_not_open', self.approve, request)
        self.assertCoded('name_change_request_not_found', services.review_name_change_request, self.verifier, 'pas-un-uuid', 'APPROVE')

    def test_a_name_changed_elsewhere_voids_the_request_on_approval(self):
        request = self.ready()
        Organization.objects.filter(pk=self.org.pk).update(name='Changé par un autre moyen')
        self.assertCoded('name_changed_meanwhile', self.approve, Request.objects.get(pk=request.pk))
        done = Request.objects.get(pk=request.pk)
        self.assertEqual((done.status, done.void_reason), ('VOID', 'name_changed_meanwhile'))
        self.assertEqual(self.fresh().legal_name, '')
        self.assertEqual(len(self.events('voided')), 1)

    def test_a_suspended_organization_is_not_renamed(self):
        request = self.ready()
        make_suspended(self.fresh())
        self.assertCoded('organization_not_operational', self.approve, request)
        self.assertEqual(Request.objects.get().status, 'PENDING_REVIEW')
        self.assertEqual(self.fresh().legal_name, '')

    def test_an_expired_request_cannot_be_decided(self):
        request = self.ready()
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=61))
        self.assertCoded('name_change_not_open', self.approve, request)

    def test_rename_never_touches_the_other_axes(self):
        request = self.ready()
        before = self.fresh()
        self.approve(request)
        after = self.fresh()
        for field in ('lifecycle_status', 'active_restriction_measures', 'primary_admin_state', 'creation_review_status', 'assurance_level'):
            self.assertEqual(getattr(before, field), getattr(after, field), field)


# --- Annulation et effets du cycle de vie -------------------------------------------------------------------------

class CancelAndLifecycleTests(NameChangeBase):
    def setUp(self):
        super().setUp()
        self.lock()

    def test_the_requester_and_the_effective_owner_may_cancel(self):
        request = self.ask(actor=self.admin)
        done = services.cancel_name_change_request(self.owner, self.org.pk, request.pk)
        self.assertEqual(done.status, 'CANCELLED')
        request = self.ask(actor=self.admin)
        self.assertEqual(services.cancel_name_change_request(self.admin, self.org.pk, request.pk).status, 'CANCELLED')
        self.assertEqual(self.audit('ORG_NAME_CHANGE_CANCELLED').count(), 2)
        self.assertEqual(len(self.events('cancelled')), 2)

    def test_another_administrator_cannot_cancel_it(self):
        request = self.ask()
        other = make_user('admin2')
        services.add_member(self.owner, self.org.pk, other.pk, ADMIN)
        with self.assertRaises(Exception) as caught:
            services.cancel_name_change_request(other, self.org.pk, request.pk)
        self.assertEqual(caught.exception.get_codes(), DENY_PERMISSION)
        for user in (self.editor, self.analyst):
            with self.assertRaises(Exception) as caught:
                services.cancel_name_change_request(user, self.org.pk, request.pk)
            self.assertEqual(caught.exception.get_codes(), DENY_PERMISSION)
        self.assertEqual(Request.objects.get().status, 'DOCUMENTS_REQUIRED')

    def test_cancel_idor_and_state(self):
        request = self.ask()
        other = services.create_organization(self.outsider, 'Autre Atelier', 'ENTREPRISE')
        self.assertCoded('name_change_request_not_found', services.cancel_name_change_request, self.outsider, other.pk, request.pk)
        self.assertCoded('name_change_request_not_found', services.cancel_name_change_request, self.owner, self.org.pk, 'pas-un-uuid')
        with self.assertRaises(Exception) as caught:
            services.cancel_name_change_request(self.outsider, self.org.pk, request.pk)
        self.assertEqual(caught.exception.get_codes(), DENY_RELATION)
        services.cancel_name_change_request(self.owner, self.org.pk, request.pk)
        self.assertCoded('name_change_not_open', services.cancel_name_change_request, self.owner, self.org.pk, request.pk)

    def test_a_lost_capability_cannot_cancel(self):
        request = self.ask(actor=self.admin)
        services.change_role(self.owner, self.org.pk, Membership.objects.get(organization=self.org, user=self.admin).pk, EDITOR)
        with self.assertRaises(Exception) as caught:
            services.cancel_name_change_request(self.admin, self.org.pk, request.pk)
        self.assertEqual(caught.exception.get_codes(), DENY_PERMISSION)

    def test_closing_the_organization_voids_the_open_request(self):
        request = self.ask()
        services.request_closure(self.owner, self.org.pk, services.CLOSURE_REASONS[0], True, 'x')
        done = Request.objects.get(pk=request.pk)
        self.assertEqual((done.status, done.void_reason), ('VOID', 'organization_unavailable'))
        self.assertEqual(len(self.events('voided')), 1)
        self.assertIn('reason=organization_unavailable', self.audit('ORG_NAME_CHANGE_VOIDED').get().details)

    def test_archiving_by_the_staff_voids_it_too(self):
        request = self.ask()
        staff = self.staff('arch', 'Administrateur')
        services.archive_by_staff(staff, self.org.pk, services.STAFF_ARCHIVE_REASONS[0])
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'VOID')

    def test_the_scheduled_command_voids_expired_requests_only(self):
        request = self.ask()
        call_command('process_organization_lifecycle', verbosity=0)
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'DOCUMENTS_REQUIRED')
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=61))
        summary = services.process_organization_lifecycle()
        self.assertEqual(summary.name_changes_voided, 1)
        done = Request.objects.get(pk=request.pk)
        self.assertEqual((done.status, done.void_reason), ('VOID', 'expired'))
        self.assertEqual(services.process_organization_lifecycle().name_changes_voided, 0)  # idempotent

    def test_the_ttl_is_a_setting(self):
        request = self.ask()
        IdentitySettings.objects.update(name_change_request_ttl_days=7)
        Request.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(days=8))
        self.assertEqual(services.process_organization_lifecycle().name_changes_voided, 1)

    def test_the_command_reports_the_count(self):
        from io import StringIO

        out = StringIO()
        call_command('process_organization_lifecycle', stdout=out)
        self.assertIn('demande(s) de changement de nom classée(s) sans suite', out.getvalue())


# --- Notifications, audit, non-fuite -----------------------------------------------------------------------------

class NotificationAndLeakTests(NameChangeBase):
    def titles(self, user):
        return list(Notification.objects.filter(user=user).values_list('content', flat=True))

    def test_completion_notifies_the_requester_and_the_administrators_once(self):
        self.lock()
        request = self.ask(actor=self.admin)
        self.attach(request, validated=True)
        dispatch_outbox_now()
        Notification.objects.all().delete()
        self.approve(Request.objects.get(pk=request.pk))
        dispatch_outbox_now()
        expected = f"Le nom de « {OLD_NAME} » a été modifié. Les vérifications obtenues pour l'ancien nom sont à refaire."
        for user in (self.owner, self.admin):
            self.assertEqual(self.titles(user), [expected], user.email)
        for user in (self.editor, self.analyst, self.outsider, self.verifier):
            self.assertEqual(self.titles(user), [], user.email)

    def test_rejection_and_documents_required_are_announced_and_the_rest_is_silent(self):
        self.lock()
        request = self.ask()
        self.attach(request)
        dispatch_outbox_now()
        Notification.objects.all().delete()
        services.review_name_change_request(self.verifier, request.pk, 'DOCUMENTS_REQUIRED')
        services.review_name_change_request(self.verifier, request.pk, 'REJECT', 'other')
        dispatch_outbox_now()
        contents = self.titles(self.owner)
        self.assertEqual(len(contents), 2)
        self.assertIn(f"La demande de changement de nom de « {OLD_NAME} » n'a pas été acceptée.", contents)
        self.assertIn(f"Des pièces supplémentaires sont nécessaires pour la demande de changement de nom de « {OLD_NAME} ».", contents)
        for user in (self.editor, self.analyst):
            self.assertEqual(self.titles(user), [])

    def test_no_name_ever_reaches_the_audit_the_outbox_or_the_notifications(self):
        self.lock()
        Organization.objects.filter(pk=self.org.pk).update(legal_name=SECRET_OLD_LEGAL)
        request = self.ask(display=SECRET_DISPLAY, note=SECRET_NOTE)
        self.attach(request, validated=True)
        self.approve(Request.objects.get(pk=request.pk))
        dispatch_outbox_now()
        haystack = ' '.join(
            list(AuditLog.objects.values_list('details', flat=True))
            + [json.dumps(row.payload) for row in OutboxEvent.objects.all()]
        )
        for sentinel in (SECRET_DISPLAY, SECRET_LEGAL, SECRET_OLD_LEGAL, SECRET_NOTE, OLD_NAME, 'password'):
            self.assertNotIn(sentinel, haystack, sentinel)
        # Une notification cite le nom courant de l'organisation (celui que ses membres voient), jamais le reste.
        texts = ' '.join(
            list(Notification.objects.values_list('content', flat=True)) + list(Notification.objects.values_list('title', flat=True))
        )
        for sentinel in (SECRET_LEGAL, SECRET_OLD_LEGAL, SECRET_NOTE, OLD_NAME):
            self.assertNotIn(sentinel, texts, sentinel)
        for action in ('ORG_NAME_CHANGE_REQUESTED', 'ORG_NAME_CHANGE_REVIEWED', 'ORG_NAME_CHANGED'):
            self.assertTrue(self.audit(action).exists(), action)


# --- API --------------------------------------------------------------------------------------------------------

class ApiTests(NameChangeBase):
    def setUp(self):
        super().setUp()
        self.lock()
        self.list_url = reverse('organization_name_change_requests', args=[self.org.pk])
        self.internal_url = reverse('organization_internal', args=[self.org.pk])

    def body(self, **extra):
        data = {
            'change_type': 'LEGAL_NAME_CHANGE', 'proposed_display_name': '', 'proposed_legal_name': SECRET_LEGAL,
            'reason_code': 'legal_rename', 'note': '', 'confirm': True, 'password': 'x',
        }
        data.update(extra)
        return data

    def post(self, user=None, **extra):
        self.api.force_authenticate(user or self.owner)
        return self.api.post(self.list_url, self.body(**extra), format='json')

    def test_create_list_and_cancel(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            set(response.json()),
            {'id', 'status', 'change_type', 'current_display_name', 'current_legal_name', 'proposed_display_name',
             'proposed_legal_name', 'reason_code', 'note', 'documents', 'requested_at', 'decided_at', 'decision_reason',
             'is_mine'},
        )
        data = response.json()
        self.assertEqual((data['status'], data['documents'], data['decision_reason'], data['is_mine']), ('DOCUMENTS_REQUIRED', [], None, True))
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        request = Request.objects.get()
        document = self.attach(request)
        self.api.force_authenticate(self.admin)
        listing = self.api.get(self.list_url)
        self.assertEqual(listing.status_code, 200)
        results = listing.json()['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['is_mine'], False)
        self.assertEqual(results[0]['documents'], [{'id': str(document.pk), 'document_type': 'RCCM', 'status': 'EN_ATTENTE'}])
        self.assertNotIn('requested_by', results[0])
        self.assertNotIn('file', json.dumps(results[0]))
        cancel = self.api.post(reverse('organization_name_change_cancel', args=[self.org.pk, request.pk]))
        self.assertEqual(cancel.status_code, 403)
        self.assertEqual(cancel.json()['code'], DENY_PERMISSION)
        self.api.force_authenticate(self.owner)
        cancel = self.api.post(reverse('organization_name_change_cancel', args=[self.org.pk, request.pk]))
        self.assertEqual((cancel.status_code, cancel.json()['status']), (200, 'CANCELLED'))
        again = self.api.post(reverse('organization_name_change_cancel', args=[self.org.pk, request.pk]))
        self.assertEqual((again.status_code, again.json()['code']), (409, 'name_change_not_open'))

    def test_error_codes(self):
        self.assertEqual(self.post(proposed_legal_name='').status_code, 400)
        self.assertIn('proposed_legal_name', self.post(proposed_legal_name='').json())
        self.assertEqual(self.post(confirm=False).status_code, 400)
        self.assertEqual(self.post(password='faux').json()['code'], 'reauthentication_failed')
        self.assertEqual(self.post(password='faux').status_code, 403)
        self.assertEqual(self.post().status_code, 201)
        response = self.post()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'name_change_already_open'))

    def test_not_required_when_the_name_is_free(self):
        KycDocument.objects.all().delete()
        response = self.post()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'name_change_not_required'))

    def test_permissions(self):
        for user, status_code in ((self.editor, 403), (self.analyst, 403), (self.outsider, 403)):
            with self.subTest(user=user.email):
                self.assertEqual(self.post(user).status_code, status_code)
                self.api.force_authenticate(user)
                self.assertEqual(self.api.get(self.list_url).status_code, 403)
        self.api.force_authenticate(None)
        self.assertEqual(self.api.get(self.list_url).status_code, 401)
        self.assertEqual(self.api.post(self.list_url, self.body(), format='json').status_code, 401)

    def test_a_restriction_does_not_block_the_request_but_a_suspension_does(self):
        make_suspended(self.fresh(), capabilities.MEASURE_PROFILE_EDIT_BLOCK)
        self.assertEqual(self.post().status_code, 201)

    def test_internal_exposes_legal_name_and_the_open_request(self):
        Organization.objects.filter(pk=self.org.pk).update(legal_name=SECRET_OLD_LEGAL)
        self.api.force_authenticate(self.owner)
        data = self.api.get(self.internal_url).json()
        self.assertEqual((data['legal_name'], data['name_change'], data['name_locked']), (SECRET_OLD_LEGAL, {'open_request_id': None}, True))
        request = self.ask(legal='Nouvelle Denomination SARL')
        data = self.api.get(self.internal_url).json()
        self.assertEqual(data['name_change'], {'open_request_id': str(request.pk)})
        for user in (self.editor, self.analyst):
            self.api.force_authenticate(user)
            data = self.api.get(self.internal_url).json()
            self.assertEqual((data['legal_name'], data['name_change']), (None, None), user.email)
        self.api.force_authenticate(self.admin)
        data = self.api.get(self.internal_url).json()
        self.assertEqual((data['legal_name'], data['name_change']['open_request_id']), (SECRET_OLD_LEGAL, str(request.pk)))

    def test_the_legal_name_is_never_public(self):
        Organization.objects.filter(pk=self.org.pk).update(legal_name=SECRET_OLD_LEGAL)
        response = APIClient().get('/api/v1/accounts/organizations/')
        self.assertNotIn(SECRET_OLD_LEGAL, response.content.decode())
        self.assertNotIn('legal_name', response.content.decode())

    def test_patch_legal_name_and_the_lock_message(self):
        self.api.force_authenticate(self.owner)
        url = reverse('organization_detail', args=[self.org.pk])
        response = self.api.patch(url, {'legal_name': 'Autre SARL'}, format='json')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['code'], 'name_locked_by_verification')
        self.assertEqual(
            response.json()['detail'], "Le nom est verrouillé depuis la vérification. Faites une demande de modification du nom.",
        )
        KycDocument.objects.all().delete()
        response = self.api.patch(url, {'legal_name': 'Autre SARL'}, format='json')
        self.assertEqual((response.status_code, response.json()['legal_name']), (200, 'Autre SARL'))

    def test_the_kyc_upload_route_accepts_the_request_id(self):
        request = self.ask()
        self.api.force_authenticate(self.owner)
        response = self.api.post(
            reverse('organization_kyc_documents', args=[self.org.pk]),
            {'document_type': 'NAME_CHANGE_PROOF', 'file': upload(), 'name_change_request_id': str(request.pk)}, format='multipart',
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.addCleanup(self._remove_file, response.json()['id'])
        self.assertEqual(Request.objects.get().status, 'PENDING_REVIEW')


# --- Administration -------------------------------------------------------------------------------------------------

class AdminTests(NameChangeBase):
    def post_action(self, staff, action, request, extra=None):
        self.client.force_login(staff)
        data = {'action': action, '_selected_action': [str(request.pk)], 'apply': '1', 'post': 'yes', **(extra or {})}
        return self.client.post(reverse('admin:identity_organizationnamechangerequest_changelist'), data, follow=True)

    def test_the_verification_group_approves_from_the_back_office(self):
        request = self.ready()
        response = self.post_action(self.verifier, 'approve_selected', request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Request.objects.get().status, 'COMPLETED')
        self.assertEqual(self.fresh().legal_name, SECRET_LEGAL)

    def test_reject_and_documents_required_actions(self):
        self.lock()
        request = self.ask()
        self.attach(request)
        self.post_action(self.verifier, 'documents_required_selected', request)
        self.assertEqual(Request.objects.get().status, 'DOCUMENTS_REQUIRED')
        self.post_action(self.verifier, 'reject_selected', request, {'decision_reason': 'other'})
        self.assertEqual((Request.objects.get().status, Request.objects.get().decision_reason), ('REJECTED', 'other'))

    def test_other_staff_see_nothing_and_cannot_decide(self):
        request = self.ready()
        for group in ('Administrateur', 'Modérateur'):
            with self.subTest(group=group):
                staff = self.staff(f's-{group[:3]}', group)
                self.client.force_login(staff)
                self.assertEqual(self.client.get(reverse('admin:identity_organizationnamechangerequest_changelist')).status_code, 403)
                self.assertEqual(self.client.get(reverse('admin:identity_organizationnamehistory_changelist')).status_code, 403)
        self.assertEqual(Request.objects.get(pk=request.pk).status, 'PENDING_REVIEW')

    def test_the_changelist_and_history_are_read_only_for_the_verification_group(self):
        self.ready()
        self.client.force_login(self.verifier)
        self.assertEqual(self.client.get(reverse('admin:identity_organizationnamechangerequest_changelist')).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin:identity_organizationnamehistory_changelist')).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin:identity_organizationnamechangerequest_add')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:identity_organizationnamehistory_add')).status_code, 403)

    def test_a_conflicted_reviewer_does_not_see_the_request(self):
        self.ready()
        Membership.objects.create(organization=self.org, user=self.verifier, role=EDITOR, status='REMOVED')
        self.client.force_login(self.verifier)
        response = self.client.get(reverse('admin:identity_organizationnamechangerequest_changelist'))
        self.assertEqual(response.context['cl'].result_count, 0)


# --- Gardes d'architecture --------------------------------------------------------------------------------------

class GuardTests(NameChangeBase):
    def test_the_module_never_takes_a_plan_a_price_or_a_payment(self):
        import inspect

        source = inspect.getsource(name_changes).lower()
        for forbidden in ('plan', 'price', 'prix', 'payment', 'subscription', 'entitlement'):
            self.assertNotIn(f'import {forbidden}', source)
            self.assertNotIn(f'.{forbidden}', source)

    def test_a_plan_cannot_unlock_the_name(self):
        """Règles 2 et 3 : le verrou ne dépend que des pièces et des demandes."""
        import inspect

        from . import organizations

        source = inspect.getsource(organizations.name_is_locked) + inspect.getsource(organizations.has_verification_pieces)
        for forbidden in ('plan', 'entitlement', 'subscription', 'price'):
            self.assertNotIn(forbidden, source.lower())

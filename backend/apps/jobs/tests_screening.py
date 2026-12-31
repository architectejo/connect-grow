"""ECA-09-S2 : questions de présélection d'une offre (définition, gel, termes refusés, lecture)."""
import json
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.moderation.models import AuditLog

from . import services
from .models import JobApplication, JobOffer, JobSettings
from .tests import Base

YES_NO = {'kind': 'YES_NO', 'text': 'Avez-vous un permis de conduire ?', 'required': True}
CHOICE = {'kind': 'SINGLE_CHOICE', 'text': 'Disponibilité ?', 'options': ['Immédiate', 'Dans un mois']}
SHORT = {'kind': 'SHORT_TEXT', 'text': "Quel outil maîtrisez-vous ?"}
THREE = [YES_NO, CHOICE, SHORT]


class ScreeningBase(Base):
    def setUp(self):
        super().setUp()
        JobSettings.get_solo()
        self.configure(screening_questions_enabled=True)

    def configure(self, **values):
        JobSettings.objects.filter(pk=JobSettings.SINGLETON_ID).update(**values)

    def create(self, questions, user=None, **extra):
        # `json.dumps` écrit en échappements ASCII : le client de test ne sait pas encoder une substitution isolée.
        data = {
            'title': 'Comptable senior', 'contract_type': 'CDD', 'description': 'Tenue des comptes.',
            'deadline': (timezone.now() + timedelta(days=5)).isoformat(), 'screening_questions': questions, **extra,
        }
        return self.as_user(user or self.editor).post(
            reverse('job_org_offers', args=[self.org.pk]), json.dumps(data), content_type='application/json',
        )

    def url(self, offer_id):
        return reverse('job_org_offer', args=[self.org.pk, offer_id])

    def patch(self, offer_id, user=None, **data):
        return self.as_user(user or self.editor).patch(self.url(offer_id), data, format='json')

    def created(self, questions=THREE):
        response = self.create(questions)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def stored(self, offer_id):
        return JobOffer.objects.get(pk=offer_id)

    def refusals(self):
        return AuditLog.objects.filter(action='JOB_SCREENING_TERM_REFUSED')


class DefinitionTests(ScreeningBase):
    def test_three_kinds_keep_their_order_and_their_ids(self):
        offer = self.created()
        rows = offer['screening_questions']
        self.assertEqual([row['kind'] for row in rows], ['YES_NO', 'SINGLE_CHOICE', 'SHORT_TEXT'])
        self.assertEqual([row['required'] for row in rows], [True, False, False])
        self.assertEqual([row['options'] for row in rows], [[], ['Immédiate', 'Dans un mois'], []])
        self.assertEqual(len({row['id'] for row in rows}), 3)
        self.assertEqual((offer['questions_locked'], offer['application_form']['screening_version']), (False, 1))
        response = self.patch(offer['id'], screening_questions=list(reversed(rows)))
        self.assertEqual(response.json()['screening_questions'], list(reversed(rows)))
        self.assertEqual(response.json()['application_form']['screening_version'], 2)
        entry = AuditLog.objects.get(action='JOB_OFFER_UPDATED')
        self.assertEqual(entry.details, 'status=PUBLISHED questions=3')

    def test_identical_list_without_ids_writes_nothing(self):
        offer = self.created()
        response = self.patch(offer['id'], screening_questions=THREE, title='Comptable principal')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['screening_questions'], offer['screening_questions'])
        self.assertEqual(self.stored(offer['id']).screening_version, 1)

    def test_whitespace_is_collapsed_and_html_kept_as_text(self):
        offer = self.created([{'kind': 'SHORT_TEXT', 'text': '  <b>Votre</b>\n\n  outil ?  '}])
        self.assertEqual(offer['screening_questions'][0]['text'], '<b>Votre</b> outil ?')

    def test_unknown_keys_are_never_stored(self):
        offer = self.created([{**YES_NO, 'score': 5, 'disqualifying': True, 'expected_answer': 'oui'}])
        keys = {'id', 'kind', 'text', 'required', 'options'}
        self.assertEqual(set(offer['screening_questions'][0]), keys)
        self.assertEqual(set(self.stored(offer['id']).screening_questions[0]), keys)

    def test_empty_list_removes_everything_and_absent_field_changes_nothing(self):
        offer = self.created()
        self.assertEqual(self.patch(offer['id'], title='Comptable principal').status_code, 200)
        self.assertEqual(len(self.stored(offer['id']).screening_questions), 3)
        self.assertEqual(self.patch(offer['id'], screening_questions=[]).json()['screening_questions'], [])

    def test_invalid_shapes_name_the_question_and_save_nothing(self):
        offer = self.created([YES_NO])
        invalid = (
            {'kind': 'SHORT_TEXT', 'text': '   '},
            {'kind': 'NOTE', 'text': 'Question ?'},
            {'kind': 'SHORT_TEXT', 'text': 'x' * 201},
            {'kind': 'SINGLE_CHOICE', 'text': 'Choix ?', 'options': ['Un']},
            {'kind': 'SINGLE_CHOICE', 'text': 'Choix ?', 'options': ['Oui', 'OUI']},
            {'kind': 'SINGLE_CHOICE', 'text': 'Choix ?', 'options': ['Oui', '']},
            {'kind': 'YES_NO', 'text': 'Question ?', 'options': ['Oui', 'Non']},
            {'kind': 'YES_NO', 'text': 'Question ?', 'required': 'oui'},
        )
        for question in invalid:
            response = self.patch(offer['id'], title='Autre intitulé', screening_questions=[YES_NO, question])
            self.assertEqual(response.status_code, 400, question)
            self.assertIn('Question 2 :', response.json()['screening_questions'][0])
        stored = self.stored(offer['id'])
        self.assertEqual((stored.title, stored.screening_version), ('Comptable senior', 1))

    def test_null_and_lone_surrogate_characters_are_refused(self):
        for character in ('\x00', '\ud800', '\udfff'):
            for question in (
                {'kind': 'SHORT_TEXT', 'text': f'Outil {character} ?'},
                {'kind': 'SINGLE_CHOICE', 'text': 'Choix ?', 'options': ['Un', f'Deux{character}']},
            ):
                response = self.create([question])
                self.assertEqual(response.status_code, 400, repr(question))
                self.assertIn('Question 1 :', response.json()['screening_questions'][0])
        self.assertFalse(JobOffer.objects.exists())

    def test_limits_are_read_from_the_settings(self):
        six = [{'kind': 'SHORT_TEXT', 'text': f'Question numéro {index} ?'} for index in range(6)]
        response = self.create(six)
        self.assertEqual(response.status_code, 400)
        self.assertIn('screening_questions', response.json())
        self.assertFalse(JobOffer.objects.exists())
        self.configure(screening_max_questions=6)
        self.assertEqual(self.create(six).status_code, 201)

    def test_lowered_limits_do_not_block_existing_questions(self):
        offer = self.created()
        self.configure(screening_max_questions=1, screening_question_max_length=50, screening_max_options=2)
        rows = offer['screening_questions']
        self.assertEqual(self.patch(offer['id'], screening_questions=rows[::-1]).status_code, 200)
        self.assertEqual(self.patch(offer['id'], screening_questions=rows + [YES_NO]).status_code, 400)


class SwitchTests(ScreeningBase):
    def test_closed_switch_refuses_a_different_list_only(self):
        offer = self.created()
        self.configure(screening_questions_enabled=False)
        response = self.create([YES_NO])
        self.assertEqual((response.status_code, response.json()['code']), (409, 'screening_disabled'))
        response = self.patch(offer['id'], screening_questions=[YES_NO])
        self.assertEqual((response.status_code, response.json()['code']), (409, 'screening_disabled'))
        self.assertEqual(self.create([]).status_code, 201)
        response = self.patch(offer['id'], screening_questions=THREE, title='Comptable principal')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()['screening_questions']), 3)  # la gestion lit ce qui est stocké
        detail = self.anon.get(reverse('job_offer_detail', args=[offer['id']])).json()
        self.assertEqual(detail['screening_questions'], [])

    def test_switch_is_closed_by_default(self):
        self.assertFalse(JobSettings._meta.get_field('screening_questions_enabled').default)


class ForbiddenTermTests(ScreeningBase):
    def test_case_accents_whole_words_and_audit_after_refusal(self):
        for text in ('Êtes-vous en état de GROSSESSE ?', 'Quel est votre Etat   Civil ?', "Votre carte d’électeur ?"):
            response = self.create([{'kind': 'SHORT_TEXT', 'text': text}])
            self.assertEqual(response.status_code, 400, text)
            self.assertIn("n'est pas permis", response.json()['screening_questions'][0])
        self.assertEqual(self.refusals().count(), 3)
        self.assertFalse(JobOffer.objects.exists())
        self.assertEqual(self.create([{'kind': 'SHORT_TEXT', 'text': 'Connaissez-vous la tribune ?'}]).status_code, 201)

    def test_term_in_a_choice_refused_on_patch_and_journaled_without_the_text(self):
        offer = self.created([YES_NO])
        question = {'kind': 'SINGLE_CHOICE', 'text': 'Témoin confidentiel ?', 'options': ['Religion', 'Autre']}
        response = self.patch(offer['id'], title='Autre intitulé', screening_questions=[YES_NO, question])
        self.assertEqual(response.json()['screening_questions'], ["Question 2 : le terme « religion » n'est pas permis."])
        entry = self.refusals().get()
        self.assertEqual((entry.details, entry.context_id), ('religion', self.org.pk))
        self.assertEqual(self.stored(offer['id']).title, 'Comptable senior')

    def test_term_added_later_only_applies_to_modified_questions(self):
        offer = self.created([YES_NO])
        self.configure(screening_forbidden_terms='permis de conduire')
        rows = offer['screening_questions']
        response = self.patch(offer['id'], screening_questions=rows, title='Comptable principal')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.patch(offer['id'], screening_questions=rows + [SHORT]).status_code, 200)
        rows[0]['text'] = 'Avez-vous un permis de conduire valide ?'
        self.assertEqual(self.patch(offer['id'], screening_questions=rows).status_code, 400)

    def test_empty_list_of_terms_disables_the_control(self):
        self.configure(screening_forbidden_terms='')
        self.assertEqual(self.create([{'kind': 'SHORT_TEXT', 'text': 'Votre religion ?'}]).status_code, 201)


class FrozenQuestionsTests(ScreeningBase):
    def assert_locked(self, offer_id, questions):
        response = self.patch(offer_id, screening_questions=questions)
        self.assertEqual((response.status_code, response.json().get('code')), (409, 'screening_questions_locked'))

    def test_any_change_is_refused_once_an_application_exists_even_withdrawn(self):
        offer = self.created()
        rows = offer['screening_questions']
        application_id = self.apply(self.stored(offer['id'])).json()['id']
        with self.captureOnCommitCallbacks(execute=True):
            services.withdraw(self.candidate, application_id)
        for questions in (rows[::-1], rows[:2], rows + [YES_NO], [{**rows[0], 'required': False}, *rows[1:]]):
            self.assert_locked(offer['id'], questions)
        self.assertEqual(self.patch(offer['id'], status='CLOSED').status_code, 200)
        self.assertEqual(self.patch(offer['id'], status='PUBLISHED').status_code, 200)
        self.assert_locked(offer['id'], [])
        response = self.patch(offer['id'], screening_questions=rows, title='Comptable principal')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['questions_locked'])
        listing = self.as_user(self.owner).get(reverse('job_org_offers', args=[self.org.pk])).json()
        self.assertTrue(listing['results'][0]['questions_locked'])

    def test_first_application_committed_while_the_editor_waits_for_the_lock(self):
        """Le gel est vérifié sous le verrou : la candidature arrivée entre-temps est vue."""
        offer = self.created([YES_NO])
        real_lock = services.lock_row

        def lock_row(model, pk, **kwargs):
            now = timezone.now()
            JobApplication.objects.create(
                offer_id=pk, candidate_id=self.candidate.pk, applied_at=now, consent_at=now, consent_version='test',
            )
            real_lock(model, pk, **kwargs)

        with mock.patch.object(services, 'lock_row', lock_row):
            self.assert_locked(offer['id'], [SHORT])
        self.assertEqual(self.stored(offer['id']).screening_version, 1)


class ReadingAndRightsTests(ScreeningBase):
    def test_public_detail_shows_questions_and_public_list_does_not(self):
        offer = self.created()
        detail = self.anon.get(reverse('job_offer_detail', args=[offer['id']])).json()
        self.assertEqual(detail['screening_questions'], offer['screening_questions'])
        self.assertEqual(detail['application_form']['screening_answer_max_length'], 500)
        self.assertNotIn('questions_locked', detail)
        row = self.anon.get(reverse('job_offer_list')).json()['results'][0]
        self.assertNotIn('screening_questions', row)

    def test_offer_without_question_is_unchanged(self):
        offer = self.offer()
        detail = self.anon.get(reverse('job_offer_detail', args=[offer.pk])).json()
        self.assertEqual((detail['screening_questions'], detail['application_form']['screening_version']), ([], 0))

    def test_management_list_query_count_does_not_grow_with_offers(self):
        url = reverse('job_org_offers', args=[self.org.pk])
        client = self.as_user(self.owner)
        self.created()
        with CaptureQueriesContext(connection) as one:
            client.get(url)
        self.created()
        self.created()
        with CaptureQueriesContext(connection) as three:
            client.get(url)
        self.assertEqual(len(one), len(three))

    def test_writing_rights_are_unchanged(self):
        offer = self.created([YES_NO])
        for user in (self.analyst, self.stranger, self.other_owner):
            self.assertEqual(self.create([YES_NO], user=user).status_code, 403, user.email)
            self.assertEqual(self.patch(offer['id'], user=user, screening_questions=[]).status_code, 403, user.email)
        self.assertEqual(self.anon.patch(self.url(offer['id']), {}, format='json').status_code, 401)

    def test_offer_form(self):
        url = reverse('job_org_offer_form', args=[self.org.pk])
        for user in (self.owner, self.admin, self.editor):
            response = self.as_user(user).get(url)
            self.assertEqual(response.status_code, 200, user.email)
            self.assertEqual(response['Cache-Control'], 'private, no-store')
        screening = response.json()['screening']
        self.assertEqual(set(screening), {
            'enabled', 'max_questions', 'question_max_length', 'max_options', 'option_max_length', 'guidance_text',
        })
        self.assertEqual((screening['enabled'], screening['max_questions']), (True, 5))
        for user in (self.analyst, self.stranger, self.other_owner):
            self.assertEqual(self.as_user(user).get(url).status_code, 403, user.email)
        self.assertEqual(self.anon.get(url).status_code, 401)

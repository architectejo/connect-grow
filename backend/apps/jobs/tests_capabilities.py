"""ECA-09-S1 : qui peut faire quoi sur les offres d'emploi et les candidatures, action par action.

Ce fichier est le témoin du renommage des capacités : il a été écrit et vert AVANT, et ne change pas ensuite. Les attentes
sont donc posées à la main, uniquement par HTTP, sans lire la matrice d'`identity` ni citer un nom de capacité.

Coût : une seule base (`setUpTestData`) ; chaque état d'organisation et chaque appel s'exécutent dans un point de sauvegarde
annulé, si bien que tous les acteurs jouent la même action sur les mêmes données.
"""
from contextlib import contextmanager
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.identity.models import Membership, Organization, User
from apps.identity.testing import make_archived, make_closing, make_dormant, make_suspended
from apps.moderation.models import Sanction

from .models import JobApplication, JobOffer

ROLES = ('OWNER', 'ADMIN', 'EDITOR', 'ANALYST', 'MEMBER')
ACTORS = (*ROLES, 'STRANGER')

O = 'permis'
P = '403 DENY_PERMISSION'
R = '403 DENY_RESTRICTION PUBLICATION_BLOCK'
E = '403 DENY_OBJECT_STATE'
S = '403 DENY_SECURITY'
L = '403 DENY_RELATION'
N = '404 application_not_found'  # candidatures : le même 404 pour tout refus

# Action -> ligne du tableau.
ACTIONS = {
    'liste': 'lire', 'fiche gérée': 'lire',
    'créer': 'écrire', 'créer un brouillon': 'écrire', 'modifier': 'écrire', 'modifier un brouillon': 'écrire',
    'publier': 'écrire', 'rouvrir': 'écrire', 'brouillon vers fermée': 'écrire', 'fermer en modifiant': 'écrire',
    'fermer': 'retirer', 'dépublier': 'retirer', 'dépublier une offre fermée': 'retirer',
    'refermer une offre fermée': 'retirer', 'supprimer': 'retirer',
    'liste des candidatures': 'candidatures',
    'CV': 'dossier', 'statut': 'dossier',
}

ACTIVE = {
    #                OWNER ADMIN EDITOR ANALYST MEMBER STRANGER
    'lire':         (O,    O,    O,     O,      P,     L),
    'écrire':       (O,    O,    O,     P,      P,     L),
    'retirer':      (O,    O,    O,     P,      P,     L),
    'candidatures': (O,    O,    P,     P,      P,     L),
    'dossier':      (O,    O,    N,     N,      N,     N),
}
PUBLICATION_BLOCKED = {
    **ACTIVE,
    'écrire':       (R,    R,    R,     P,      P,     L),  # `retirer` reste permis (ADR 0011 §19.2, ECA-CAP-J)
}
NO_DOSSIER = (N,) * 6
CLOSING = {
    'lire':         (O,    O,    O,     O,      P,     L),
    'écrire':       (E,    E,    E,     E,      E,     L),
    'retirer':      (E,    E,    E,     E,      E,     L),
    'candidatures': (E,    E,    E,     E,      E,     L),
    'dossier':      NO_DOSSIER,
}


def _everywhere(row):
    return {**dict.fromkeys(('lire', 'écrire', 'retirer', 'candidatures'), row), 'dossier': NO_DOSSIER}


ARCHIVED = _everywhere((E, E, E, E, E, L))
ERASED = _everywhere((L,) * 6)
SUSPENDED = _everywhere((S, S, S, S, S, L))


def make_erased(organization):
    make_archived(organization)
    Organization.objects.filter(pk=organization.pk).update(lifecycle_status='ERASED')


def _measure(code):
    return lambda organization: make_suspended(organization, measure=code)


# État -> (préparations, attentes). Une action par ligne du tableau.
OTHER_STATES = {
    'DORMANT': ((make_dormant,), ACTIVE),
    'ARCHIVED': ((make_archived,), ARCHIVED),
    'ERASED': ((make_erased,), ERASED),
    'FULL_SUSPENSION': ((_measure('FULL_SUSPENSION'),), SUSPENDED),
    'PUBLIC_VISIBILITY_HIDDEN': ((_measure('PUBLIC_VISIBILITY_HIDDEN'),), ACTIVE),
    'CONTACT_BLOCK': ((_measure('CONTACT_BLOCK'),), ACTIVE),
    'MESSAGING_BLOCK': ((_measure('MESSAGING_BLOCK'),), ACTIVE),
    'REVIEW_REPLY_BLOCK': ((_measure('REVIEW_REPLY_BLOCK'),), ACTIVE),
    'TEAM_CHANGES_BLOCK': ((_measure('TEAM_CHANGES_BLOCK'),), ACTIVE),
    'PUBLICATION_BLOCK + PROFILE_EDIT_BLOCK': (
        (_measure('PUBLICATION_BLOCK'), _measure('PROFILE_EDIT_BLOCK')), PUBLICATION_BLOCKED),
    'CLOSING + PUBLICATION_BLOCK': ((make_closing, _measure('PUBLICATION_BLOCK')), CLOSING),
    'CLOSING + FULL_SUSPENSION': ((make_closing, _measure('FULL_SUSPENSION')), SUSPENDED),
}
REPRESENTATIVES = ('fiche gérée', 'modifier', 'fermer', 'liste des candidatures', 'CV', 'statut')


@contextmanager
def undone():
    """Point de sauvegarde toujours annulé : ce qui s'y passe n'a pas eu lieu pour la suite du test."""
    savepoint = transaction.savepoint()
    try:
        yield
    finally:
        transaction.savepoint_rollback(savepoint)


def outcome(response):
    if response.status_code in (200, 201, 204):
        return O
    body = response.json()
    return ' '.join([str(response.status_code), str(body.get('code', body)), *filter(None, [body.get('measure')])])


class JobRightsBase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='Atelier Démo', org_type='ENTREPRISE')
        cls.users = {}
        for role in ROLES:
            cls.users[role] = cls.make_user(role.lower())
            Membership.objects.create(organization=cls.org, user=cls.users[role], role=role)
        cls.users['STRANGER'] = cls.make_user('etranger')
        other = Organization.objects.create(name='Boutique Démo', org_type='BOUTIQUE')
        Membership.objects.create(organization=other, user=cls.users['STRANGER'], role='OWNER')
        cls.offers = {
            'draft': cls.make_offer(JobOffer.STATUS_DRAFT),
            'published': cls.make_offer(JobOffer.STATUS_PUBLISHED),
            'closed': cls.make_offer(JobOffer.STATUS_CLOSED),
            'recruiting': cls.make_offer(JobOffer.STATUS_PUBLISHED),
        }
        cls.application = JobApplication.objects.create(
            offer_id=cls.offers['recruiting'], candidate_id=cls.make_user('candidat').pk, applied_at=timezone.now(),
            consent_at=timezone.now(), consent_version='1',
            cv=SimpleUploadedFile('cv.pdf', b'%PDF-1.4\n%%EOF\n', content_type='application/pdf'),
        ).pk

    @staticmethod
    def make_user(name):
        return User.objects.create_user(email=f'{name}@example.com', password='x', full_name=name)

    @classmethod
    def make_offer(cls, status):
        return JobOffer.objects.create(
            organization_id=cls.org.pk, title='Menuisier confirmé', contract_type='CDI',
            description='Fabrication de meubles.', deadline=timezone.now() + timedelta(days=10), status=status,
            published_at=None if status == JobOffer.STATUS_DRAFT else timezone.now(),
        ).pk

    def setUp(self):
        self.clients = {}
        for actor, user in self.users.items():
            self.clients[actor] = APIClient()
            self.clients[actor].force_authenticate(user)

    def organization(self):
        """Instance fraîche : un état annulé ne doit pas survivre en mémoire."""
        return Organization.objects.get(pk=self.org.pk)

    def perform(self, client, action):
        listing = reverse('job_org_offers', args=[self.org.pk])

        def offer(key):
            return reverse('job_org_offer', args=[self.org.pk, self.offers[key]])

        def patch(key, body):
            return client.patch(offer(key), body, format='json')

        def create(**extra):
            return client.post(listing, {
                'title': 'Comptable senior', 'contract_type': 'CDD', 'description': 'Tenue des comptes.',
                'deadline': (timezone.now() + timedelta(days=5)).isoformat(), **extra}, format='json')

        calls = {
            'liste': lambda: client.get(listing),
            'fiche gérée': lambda: client.get(offer('published')),
            'créer': create,
            'créer un brouillon': lambda: create(status='DRAFT'),
            'modifier': lambda: patch('published', {'title': 'Menuisier principal'}),
            'modifier un brouillon': lambda: patch('draft', {'title': 'Menuisier principal'}),
            'publier': lambda: patch('draft', {'status': 'PUBLISHED'}),
            'rouvrir': lambda: patch('closed', {'status': 'PUBLISHED'}),
            'brouillon vers fermée': lambda: patch('draft', {'status': 'CLOSED'}),
            'fermer en modifiant': lambda: patch('published', {'status': 'CLOSED', 'title': 'Menuisier principal'}),
            'fermer': lambda: patch('published', {'status': 'CLOSED'}),
            'dépublier': lambda: patch('published', {'status': 'DRAFT'}),
            'dépublier une offre fermée': lambda: patch('closed', {'status': 'DRAFT'}),
            'refermer une offre fermée': lambda: patch('closed', {'status': 'CLOSED'}),
            'supprimer': lambda: client.delete(offer('published')),
            'liste des candidatures': lambda: client.get(
                reverse('job_org_applications', args=[self.org.pk, self.offers['recruiting']])),
            'CV': lambda: client.get(reverse('job_application_cv', args=[self.application])),
            'statut': lambda: client.patch(
                reverse('job_application_status', args=[self.application]), {'status': 'INTERVIEW'}, format='json'),
        }
        return calls[action]()

    def check(self, actions, expected, state):
        for action in actions:
            for actor, wanted in zip(ACTORS, expected[ACTIONS[action]], strict=True):
                with self.subTest(state=state, action=action, actor=actor), undone():
                    self.assertEqual(outcome(self.perform(self.clients[actor], action)), wanted)


class JobActionsMatrixTests(JobRightsBase):
    """Tous les acteurs x toutes les actions, dans les quatre états du tableau."""

    def test_active_organization(self):
        self.check(ACTIONS, ACTIVE, 'ACTIVE')

    def test_publication_block(self):
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.check(ACTIONS, PUBLICATION_BLOCKED, 'PUBLICATION_BLOCK')

    def test_profile_edit_block(self):
        make_suspended(self.organization(), measure='PROFILE_EDIT_BLOCK')
        self.check(ACTIONS, ACTIVE, 'PROFILE_EDIT_BLOCK')

    def test_closing_organization(self):
        make_closing(self.organization())
        self.check(ACTIONS, CLOSING, 'CLOSING')

    def test_an_anonymous_visitor_manages_nothing(self):
        anonymous = APIClient()
        for action in ACTIONS:
            with self.subTest(action=action), undone():
                self.assertEqual(self.perform(anonymous, action).status_code, 401)


class JobRightsByStateTests(JobRightsBase):
    def test_every_other_state(self):
        for state, (preparations, expected) in OTHER_STATES.items():
            with undone():
                for prepare in preparations:
                    prepare(self.organization())
                self.check(REPRESENTATIVES, expected, state)

    def test_a_sanctioned_account_can_do_nothing(self):
        Sanction.objects.create(
            user=self.users['OWNER'], sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='x')
        for action in ACTIONS:
            with self.subTest(action=action), undone():
                self.assertEqual(
                    outcome(self.perform(self.clients['OWNER'], action)),
                    N if ACTIONS[action] == 'dossier' else S)


class RefusalOrderTests(JobRightsBase):
    """Le droit est contrôlé avant toute règle métier ; la forme du corps, elle, est validée d'abord par la vue."""

    def patch(self, actor, key, body):
        return outcome(self.clients[actor].patch(
            reverse('job_org_offer', args=[self.org.pk, self.offers[key]]), body, format='json'))

    def test_the_right_comes_before_the_business_rules(self):
        self.assertEqual(self.patch('ANALYST', 'published', {'title': 'abc'}), P)
        self.assertTrue(self.patch('OWNER', 'published', {'title': 'abc'}).startswith('400'))
        self.assertEqual(self.patch('ANALYST', 'recruiting', {'status': 'DRAFT'}), P)
        self.assertEqual(self.patch('OWNER', 'recruiting', {'status': 'DRAFT'}), '409 offer_has_applications')
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.assertEqual(self.patch('OWNER', 'published', {'title': 'abc'}), R)
        # Retirer reste permis sous cette mesure : c'est la règle métier qui répond, plus la restriction.
        self.assertEqual(self.patch('OWNER', 'recruiting', {'status': 'DRAFT'}), '409 offer_has_applications')

    def test_an_offer_closed_under_publication_block_cannot_be_reopened(self):
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.assertEqual(self.patch('OWNER', 'published', {'status': 'CLOSED'}), O)
        self.assertEqual(self.patch('OWNER', 'published', {'status': 'PUBLISHED'}), R)
        self.assertEqual(self.patch('OWNER', 'published', {'status': 'CLOSED', 'title': 'Autre titre'}), R)

    def test_the_body_shape_is_checked_first(self):
        self.assertTrue(self.patch('ANALYST', 'published', {'contract_type': 'AUTRE'}).startswith('400'))

    def test_an_empty_patch_needs_the_right_to_edit(self):
        for actor, wanted in (('OWNER', O), ('ANALYST', P)):
            with self.subTest(actor=actor), undone():
                self.assertEqual(self.patch(actor, 'published', {}), wanted)

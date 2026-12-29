"""ECA-11-S1 : qui peut faire quoi sur les campagnes d'une ONG, action par action.

Ce fichier est le témoin du renommage des capacités : il a été écrit et vert AVANT, et ne change pas ensuite. Les attentes
sont donc posées à la main, uniquement par HTTP, sans lire la matrice d'`identity` ni citer un nom de capacité.

Coût : une seule base (`setUpTestData`) ; chaque état d'organisation et chaque appel s'exécutent dans un point de sauvegarde
annulé, si bien que tous les acteurs jouent la même action sur les mêmes données.
"""
import uuid
from contextlib import contextmanager
from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.identity.models import Membership, Organization, User
from apps.identity.testing import make_archived, make_closing, make_dormant, make_suspended
from apps.moderation.models import Sanction
from apps.payments.tests_support import ctx_header

from .models import Campaign
from .tests import CampaignsBase

ROLES = ('OWNER', 'ADMIN', 'EDITOR', 'ANALYST', 'MEMBER')
ACTORS = (*ROLES, 'STRANGER')  # l'étranger est administrateur principal d'une AUTRE ONG

O = 'permis'
P = '403 DENY_PERMISSION'
R = '403 DENY_RESTRICTION PROFILE_EDIT_BLOCK'
E = '403 DENY_OBJECT_STATE'
S = '403 DENY_SECURITY'
L = '403 DENY_RELATION'
N = '404 not_found'

# Action -> ligne du tableau.
ACTIONS = {
    'liste': 'lister',
    'fiche gérée': 'lire',
    'créer': 'créer',
    'modifier': 'modifier', 'modifier une campagne active': 'modifier', 'prolonger': 'modifier',
    'reprendre les dons': 'modifier', 'pause et texte': 'modifier', 'publier': 'modifier',
    'clôturer': 'retirer', 'pause seule': 'retirer', 'photo retirée seule': 'retirer', 'pause et photo': 'retirer',
    'dons reçus': 'retirer',
}

ACTIVE = {
    #            OWNER ADMIN EDITOR ANALYST MEMBER STRANGER
    'lister':   (O,    O,    O,     O,      P,     L),
    'lire':     (O,    O,    O,     O,      P,     N),
    'créer':    (O,    O,    P,     P,      P,     L),
    'modifier': (O,    O,    P,     P,      P,     N),
    'retirer':  (O,    O,    P,     P,      P,     N),
}
PROFILE_BLOCKED = {
    **ACTIVE,
    'créer':    (R,    R,    P,     P,      P,     L),
    'modifier': (R,    R,    P,     P,      P,     N),
    'retirer':  (R,    R,    P,     P,      P,     N),
}
CLOSING = {
    'lister':   (E,    E,    E,     E,      E,     L),
    'lire':     (O,    O,    O,     O,      P,     N),
    'créer':    (E,    E,    E,     E,      E,     L),
    'modifier': (E,    E,    E,     E,      E,     N),
    'retirer':  (E,    E,    E,     E,      E,     N),
}


def _everywhere(by_header, by_object):
    return {'lister': by_header, 'créer': by_header, 'lire': by_object, 'modifier': by_object, 'retirer': by_object}


ARCHIVED = _everywhere((E, E, E, E, E, L), (E, E, E, E, E, N))
ERASED = _everywhere((L,) * 6, (N,) * 6)
SUSPENDED = _everywhere((S, S, S, S, S, L), (S, S, S, S, S, N))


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
        (_measure('PUBLICATION_BLOCK'), _measure('PROFILE_EDIT_BLOCK')), PROFILE_BLOCKED),
    'CLOSING + PUBLICATION_BLOCK': ((make_closing, _measure('PUBLICATION_BLOCK')), CLOSING),
    'CLOSING + FULL_SUSPENSION': ((make_closing, _measure('FULL_SUSPENSION')), SUSPENDED),
}
REPRESENTATIVES = ('liste', 'fiche gérée', 'créer', 'modifier', 'clôturer')


@contextmanager
def undone():
    """Point de sauvegarde toujours annulé : ce qui s'y passe n'a pas eu lieu pour la suite du test."""
    savepoint = transaction.savepoint()
    try:
        yield
    finally:
        transaction.savepoint_rollback(savepoint)


def outcome(response):
    if response.status_code in (200, 201):
        return O
    body = response.json()
    return ' '.join([str(response.status_code), str(body.get('code', body)), *filter(None, [body.get('measure')])])


class CampaignRightsBase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name='ONG Démo', org_type='ONG')
        cls.users = {}
        for role in ROLES:
            cls.users[role] = cls.make_user(role.lower())
            Membership.objects.create(organization=cls.org, user=cls.users[role], role=role)
        cls.users['STRANGER'] = cls.make_user('etranger')
        other = Organization.objects.create(name='Autre ONG Démo', org_type='ONG')
        Membership.objects.create(organization=other, user=cls.users['STRANGER'], role='OWNER')
        cls.campaigns = {
            'draft': cls.make_campaign(Campaign.DRAFT),
            'active': cls.make_campaign(Campaign.ACTIVE),
            'paused': cls.make_campaign(Campaign.ACTIVE, donations_enabled=False),
        }

    @staticmethod
    def make_user(name):
        return User.objects.create_user(email=f'{name}@example.com', password='x', full_name=name)

    @classmethod
    def make_campaign(cls, status, **fields):
        return Campaign.objects.create(
            organization_id=cls.org.pk, created_by_id=uuid.uuid4(), title='Des livres pour Makala',
            description='Une campagne fictive pour une bibliothèque.', funds_use='Achat de livres et de rayonnages.',
            goal_amount=1000, currency='USD', ends_at=timezone.now() + timedelta(days=30), status=status,
            published_at=None if status == Campaign.DRAFT else timezone.now(), **fields,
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
        header = ctx_header('ORGANIZATION', self.org.pk)

        def detail(key):
            return reverse('campaigns-manage-detail', args=[self.campaigns[key]])

        def patch(key, body):
            return client.patch(detail(key), body, format='json')

        def post(route, key):
            return client.post(reverse(route, args=[self.campaigns[key]]), {}, format='json')

        later = (timezone.now() + timedelta(days=60)).isoformat()
        calls = {
            'liste': lambda: client.get(reverse('campaigns-manage'), **header),
            'fiche gérée': lambda: client.get(detail('active')),
            'créer': lambda: client.post(reverse('campaigns-manage'), {
                'title': 'Des bancs pour Masina', 'description': 'Une autre campagne fictive pour une école.',
                'funds_use': 'Achat de bancs et de tableaux.', 'goal_amount': '500.00', 'currency': 'USD',
                'ends_at': later}, format='json', **header),
            'modifier': lambda: patch('draft', {'title': 'Des cahiers pour Makala'}),
            'modifier une campagne active': lambda: patch(
                'active', {'description': 'Une description mise à jour de la campagne.'}),
            'prolonger': lambda: patch('active', {'ends_at': later}),
            'reprendre les dons': lambda: patch('paused', {'donations_enabled': True}),
            'pause et texte': lambda: patch('active', {
                'donations_enabled': False, 'description': 'Une description mise à jour de la campagne.'}),
            'publier': lambda: post('campaigns-publish', 'draft'),
            'clôturer': lambda: post('campaigns-close', 'active'),
            'pause seule': lambda: patch('active', {'donations_enabled': False}),
            'photo retirée seule': lambda: patch('active', {'image': None}),
            'pause et photo': lambda: patch('active', {'donations_enabled': False, 'image': None}),
            'dons reçus': lambda: client.get(
                reverse('campaigns-manage-donations', args=[self.campaigns['active']])),
        }
        return calls[action]()

    def check(self, actions, expected, state):
        for action in actions:
            for actor, wanted in zip(ACTORS, expected[ACTIONS[action]], strict=True):
                with self.subTest(state=state, action=action, actor=actor), undone():
                    self.assertEqual(outcome(self.perform(self.clients[actor], action)), wanted)


class CampaignActionsMatrixTests(CampaignRightsBase):
    """Tous les acteurs x toutes les actions, dans les quatre états du tableau."""

    def test_active_organization(self):
        self.check(ACTIONS, ACTIVE, 'ACTIVE')

    def test_publication_block(self):
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.check(ACTIONS, ACTIVE, 'PUBLICATION_BLOCK')

    def test_profile_edit_block(self):
        make_suspended(self.organization(), measure='PROFILE_EDIT_BLOCK')
        self.check(ACTIONS, PROFILE_BLOCKED, 'PROFILE_EDIT_BLOCK')

    def test_closing_organization(self):
        make_closing(self.organization())
        self.check(ACTIONS, CLOSING, 'CLOSING')

    def test_an_anonymous_visitor_manages_nothing(self):
        anonymous = APIClient()
        for action in ACTIONS:
            with self.subTest(action=action), undone():
                self.assertEqual(self.perform(anonymous, action).status_code, 401)


class CampaignRightsByStateTests(CampaignRightsBase):
    def test_every_other_state(self):
        for state, (preparations, expected) in OTHER_STATES.items():
            with undone():
                for prepare in preparations:
                    prepare(self.organization())
                self.check(REPRESENTATIVES, expected, state)

    def test_a_hidden_ngo_cannot_publish(self):
        make_suspended(self.organization(), measure='PUBLIC_VISIBILITY_HIDDEN')
        hidden = '409 organization_not_public'
        self.check(('publier',), {'modifier': (hidden, hidden, P, P, P, N)}, 'PUBLIC_VISIBILITY_HIDDEN')

    def test_a_sanctioned_account_can_do_nothing(self):
        Sanction.objects.create(
            user=self.users['OWNER'], sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='x')
        for action in ACTIONS:
            with self.subTest(action=action), undone():
                self.assertEqual(outcome(self.perform(self.clients['OWNER'], action)), S)


class RefusalOrderTests(CampaignRightsBase):
    """Le droit est contrôlé avant le corps et avant toute règle métier."""

    INVALID = {'goal_amount': 'beaucoup'}

    def patch(self, actor, key, body):
        return outcome(self.clients[actor].patch(
            reverse('campaigns-manage-detail', args=[self.campaigns[key]]), body, format='json'))

    def test_the_right_comes_before_the_body_and_the_business_rules(self):
        self.assertEqual(self.patch('EDITOR', 'draft', self.INVALID), P)
        self.assertTrue(self.patch('OWNER', 'draft', self.INVALID).startswith('400'))
        self.assertEqual(outcome(self.clients['EDITOR'].post(
            reverse('campaigns-publish', args=[self.campaigns['active']]))), P)
        make_suspended(self.organization(), measure='PROFILE_EDIT_BLOCK')
        self.assertEqual(self.patch('OWNER', 'draft', self.INVALID), R)

    def test_an_empty_patch_needs_the_right_to_edit(self):
        for actor, wanted in (('OWNER', O), ('EDITOR', P)):
            with self.subTest(actor=actor), undone():
                self.assertEqual(self.patch(actor, 'active', {}), wanted)


class PersonalDonationTests(CampaignsBase):
    """Donner ne demande aucune organisation ; un compte sanctionné est refusé."""

    def test_a_personal_account_donates_unless_sanctioned(self):
        campaign = self.create_campaign()
        self.assertEqual(self.donate(campaign).status_code, 201)
        Sanction.objects.create(user=self.donor2, sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='x')
        self.assertEqual(outcome(self.donate(campaign, user=self.donor2)), S)

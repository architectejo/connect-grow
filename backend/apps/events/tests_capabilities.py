"""ECA-06-S3 (CA-1 à CA-3) : qui peut faire quoi sur les événements, action par action.

Ce fichier est le témoin du renommage des capacités : il a été écrit et vert AVANT, et ne change pas ensuite. Les attentes
sont donc posées à la main, en actions, sans lire la matrice d'`identity` ni citer un nom de capacité.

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

from apps.catalog.models import City
from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER, ContextDenied
from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization, ProviderProfile, User
from apps.identity.testing import make_archived, make_closing, make_dormant, make_suspended
from apps.moderation.models import Sanction

from . import services, tokens
from .models import Event, EventCategory, Ticket, TicketOrder, TicketType

ROLES = ('OWNER', 'ADMIN', 'EDITOR', 'ANALYST', 'MEMBER')

OK = 'permis'
PERMISSION = '403 DENY_PERMISSION'
STATE = '403 DENY_OBJECT_STATE'
SECURITY = '403 DENY_SECURITY'
RELATION = '403 DENY_RELATION'
RESTRICTION = '403 DENY_RESTRICTION PUBLICATION_BLOCK'
NOT_FOUND = '404 not_found'

# --- Attentes par HTTP -------------------------------------------------------------------------------------------
# Le prestataire agit sur SES événements : l'état de l'organisation ne le concerne pas. L'étranger vise ceux de
# l'organisation : introuvables par objet, relation refusée quand il se présente au nom de l'organisation (`X-Context`).
ACTORS = (*ROLES, 'PROVIDER', 'STRANGER')
HTTP_EXPECTED = {
    # groupe, état                    OWNER        ADMIN        EDITOR       ANALYST     MEMBER      PROVIDER  STRANGER
    ('lire', 'ACTIVE'):              (OK,          OK,          OK,          OK,         PERMISSION, OK,       NOT_FOUND),
    ('lire', 'PUBLICATION_BLOCK'):   (OK,          OK,          OK,          OK,         PERMISSION, OK,       NOT_FOUND),
    ('lire', 'CLOSING'):             (OK,          OK,          OK,          OK,         PERMISSION, OK,       NOT_FOUND),
    ('lister', 'ACTIVE'):            (OK,          OK,          OK,          OK,         PERMISSION, OK,       RELATION),
    ('lister', 'PUBLICATION_BLOCK'): (OK,          OK,          OK,          OK,         PERMISSION, OK,       RELATION),
    ('lister', 'CLOSING'):           (STATE,       STATE,       STATE,       STATE,      STATE,      OK,       RELATION),
    ('créer', 'ACTIVE'):             (OK,          OK,          OK,          PERMISSION, PERMISSION, OK,       RELATION),
    ('créer', 'PUBLICATION_BLOCK'):  (RESTRICTION, RESTRICTION, RESTRICTION, PERMISSION, PERMISSION, OK,       RELATION),
    ('créer', 'CLOSING'):            (STATE,       STATE,       STATE,       STATE,      STATE,      OK,       RELATION),
    ('gérer', 'ACTIVE'):             (OK,          OK,          OK,          PERMISSION, PERMISSION, OK,       NOT_FOUND),
    ('gérer', 'PUBLICATION_BLOCK'):  (RESTRICTION, RESTRICTION, RESTRICTION, PERMISSION, PERMISSION, OK,       NOT_FOUND),
    ('gérer', 'CLOSING'):            (STATE,       STATE,       STATE,       STATE,      STATE,      OK,       NOT_FOUND),
    ('tenir', 'ACTIVE'):             (OK,          OK,          OK,          PERMISSION, PERMISSION, OK,       NOT_FOUND),
    ('tenir', 'PUBLICATION_BLOCK'):  (OK,          OK,          OK,          PERMISSION, PERMISSION, OK,       NOT_FOUND),
    ('tenir', 'CLOSING'):            (STATE,       STATE,       STATE,       STATE,      STATE,      OK,       NOT_FOUND),
    # ECA-06-S4, seul changement voulu : au contrôle, un membre non désigné n'apprend rien de l'événement.
    ('contrôler', 'ACTIVE'):            (OK,       OK,          OK,          PERMISSION, NOT_FOUND,  OK,       NOT_FOUND),
    ('contrôler', 'PUBLICATION_BLOCK'): (OK,       OK,          OK,          PERMISSION, NOT_FOUND,  OK,       NOT_FOUND),
    ('contrôler', 'CLOSING'):           (STATE,    STATE,       STATE,       STATE,      STATE,      OK,       NOT_FOUND),
}
# Action -> groupe d'attentes.
HTTP_ACTIONS = {
    'fiche gérée': 'lire', 'bilan': 'lire',
    'liste gérée': 'lister',
    'créer': 'créer',
    'modifier': 'gérer', 'publier': 'gérer', 'reporter': 'gérer',
    'ajouter un type de billet': 'gérer', 'modifier un type de billet': 'gérer',
    'annuler': 'tenir', 'scanner': 'contrôler', 'vérifier': 'contrôler',
}

# --- Attentes par `authorize_on` (états sans parcours HTTP) ----------------------------------------------------------
MEMBERS = (*ROLES, 'STRANGER')
UNCHANGED = {  # l'état ne change rien : le rôle seul décide
    #            OWNER ADMIN EDITOR ANALYST     MEMBER      STRANGER
    'lire':     (OK,   OK,   OK,    OK,         PERMISSION, RELATION),
    'créer':    (OK,   OK,   OK,    PERMISSION, PERMISSION, RELATION),
    'modifier': (OK,   OK,   OK,    PERMISSION, PERMISSION, RELATION),
    'annuler':  (OK,   OK,   OK,    PERMISSION, PERMISSION, RELATION),
    'scanner':  (OK,   OK,   OK,    PERMISSION, PERMISSION, RELATION),
}


def _everywhere(row):
    return dict.fromkeys(UNCHANGED, row)


ARCHIVED = _everywhere((STATE, STATE, STATE, STATE, STATE, RELATION))
SUSPENDED = _everywhere((SECURITY, SECURITY, SECURITY, SECURITY, SECURITY, RELATION))
ERASED = _everywhere((RELATION,) * 6)
PUBLICATION_BLOCKED = {
    **UNCHANGED,
    'créer':    (RESTRICTION, RESTRICTION, RESTRICTION, PERMISSION, PERMISSION, RELATION),
    'modifier': (RESTRICTION, RESTRICTION, RESTRICTION, PERMISSION, PERMISSION, RELATION),
}
CLOSING = {**ARCHIVED, 'lire': UNCHANGED['lire']}  # l'état passe avant le rôle : analyste et membre reçoivent STATE


def make_erased(organization):
    make_archived(organization)
    Organization.objects.filter(pk=organization.pk).update(lifecycle_status='ERASED')


def _measure(code):
    return lambda organization: make_suspended(organization, measure=code)


# État -> (préparations, attentes). Suspension totale ET fermeture : la suspension est contrôlée d'abord.
OTHER_STATES = {
    'DORMANT': ((make_dormant,), UNCHANGED),
    'ARCHIVED': ((make_archived,), ARCHIVED),
    'ERASED': ((make_erased,), ERASED),
    'FULL_SUSPENSION': ((_measure('FULL_SUSPENSION'),), SUSPENDED),
    'PUBLIC_VISIBILITY_HIDDEN': ((_measure('PUBLIC_VISIBILITY_HIDDEN'),), UNCHANGED),
    'CONTACT_BLOCK': ((_measure('CONTACT_BLOCK'),), UNCHANGED),
    'MESSAGING_BLOCK': ((_measure('MESSAGING_BLOCK'),), UNCHANGED),
    'REVIEW_REPLY_BLOCK': ((_measure('REVIEW_REPLY_BLOCK'),), UNCHANGED),
    'TEAM_CHANGES_BLOCK': ((_measure('TEAM_CHANGES_BLOCK'),), UNCHANGED),
    'PROFILE_EDIT_BLOCK': ((_measure('PROFILE_EDIT_BLOCK'),), UNCHANGED),
    'DORMANT + PUBLICATION_BLOCK': ((make_dormant, _measure('PUBLICATION_BLOCK')), PUBLICATION_BLOCKED),
    'CLOSING + PUBLICATION_BLOCK': ((make_closing, _measure('PUBLICATION_BLOCK')), CLOSING),
    'CLOSING + FULL_SUSPENSION': ((make_closing, _measure('FULL_SUSPENSION')), SUSPENDED),
}
# L'action, telle que le service la contrôle (publier : comme créer ; types de billets, report : comme modifier ;
# vérifier : comme scanner). Seul lien avec le code : le nom des constantes, jamais leur valeur.
CONSTANTS = {
    'lire': services.CAP_VIEW, 'créer': services.CAP_CREATE, 'modifier': services.CAP_EDIT,
    'annuler': services.CAP_CANCEL, 'scanner': services.CAP_CHECK_IN,
}


@contextmanager
def undone():
    """Point de sauvegarde toujours annulé : ce qui s'y passe n'a pas eu lieu pour la suite du test."""
    savepoint = transaction.savepoint()
    try:
        yield
    finally:
        transaction.savepoint_rollback(savepoint)


def http_outcome(response):
    if response.status_code in (200, 201):
        return OK
    body = response.json()
    return ' '.join([str(response.status_code), str(body.get('code', body)), *filter(None, [body.get('measure')])])


class EventRightsBase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.city = City.objects.create(name='Kinshasa')
        cls.category = EventCategory.objects.create(name='Culture')
        cls.org = Organization.objects.create(name='Atelier Démo', org_type='ENTREPRISE')
        cls.users = {}
        for role in ROLES:
            cls.users[role] = cls.make_user(role.lower())
            Membership.objects.create(organization=cls.org, user=cls.users[role], role=role)
        cls.users['PROVIDER'] = cls.make_user('prestataire')
        cls.users['STRANGER'] = cls.make_user('etranger')
        cls.provider = ProviderProfile.objects.create(
            user=cls.users['PROVIDER'], display_name='Prestataire Démo', bio='Atelier')
        cls.events = {
            CONTEXT_ORGANIZATION: cls.make_events(CONTEXT_ORGANIZATION, cls.org.pk),
            CONTEXT_PROVIDER: cls.make_events(CONTEXT_PROVIDER, cls.provider.pk),
        }

    @staticmethod
    def make_user(name):
        return User.objects.create_user(email=f'{name}@example.com', password='x', full_name=name)

    @classmethod
    def make_event(cls, context_type, context_id, status, starts_in):
        starts_at = timezone.now() + starts_in
        return Event.objects.create(
            organizer_context_type=context_type, organizer_context_id=context_id, created_by_id=uuid.uuid4(),
            title='Concert de démonstration', description='Une soirée fictive.', city_id=cls.city.pk,
            category=cls.category,
            venue_name='Salle Exemple', starts_at=starts_at, ends_at=starts_at + timedelta(hours=3), status=status,
            published_at=None if status == Event.DRAFT else timezone.now())

    @classmethod
    def make_events(cls, context_type, context_id):
        """Un brouillon, un événement en vente sans billet, un événement dont l'entrée est ouverte avec un billet valide."""
        draft = cls.make_event(context_type, context_id, Event.DRAFT, timedelta(days=10))
        published = cls.make_event(context_type, context_id, Event.PUBLISHED, timedelta(days=10))
        doors = cls.make_event(context_type, context_id, Event.PUBLISHED, timedelta(hours=2))
        kind = TicketType.objects.create(event=doors, name='Entrée', price=0, currency='USD', quota=50)
        order = TicketOrder.objects.create(
            event=doors, ticket_type=kind, buyer_id=uuid.uuid4(), quantity=1, unit_price=0, total_amount=0,
            currency='USD', status=TicketOrder.CONFIRMED, idempotency_key=f'fixture-{context_type}',
            fulfilled_at=timezone.now())
        ticket = Ticket.objects.create(
            order=order, sequence=0, event=doors, ticket_type=kind, holder_id=order.buyer_id)
        return {'draft': draft.pk, 'published': published.pk, 'doors': doors.pk, 'kind': kind.pk,
                'token': tokens.build_token(ticket.pk, doors.pk)}

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def organization(self):
        """Instance fraîche : un état annulé ne doit pas survivre en mémoire."""
        return Organization.objects.get(pk=self.org.pk)

    def authorization(self, user, context_type, context_id, action):
        try:
            identity_services.authorize_on(user, context_type, context_id, CONSTANTS[action])
        except ContextDenied as exc:
            return ' '.join(['403', exc.get_codes(), *filter(None, [exc.measure])])
        return OK


class EventActionsMatrixTests(EventRightsBase):
    """CA-1 et CA-2, de bout en bout : 7 acteurs x 12 actions x 3 états."""

    def setUp(self):
        self.clients = {actor: self.client_for(user) for actor, user in self.users.items()}

    def perform(self, actor, action):
        client = self.clients[actor]
        context_type, context_id = (
            (CONTEXT_PROVIDER, self.provider.pk) if actor == 'PROVIDER' else (CONTEXT_ORGANIZATION, self.org.pk))
        header = {'HTTP_X_CONTEXT': f'{context_type}:{context_id}'}
        target = self.events[context_type]
        later = timezone.now() + timedelta(days=20)
        dates = {'starts_at': later.isoformat(), 'ends_at': (later + timedelta(hours=2)).isoformat()}

        def post(route, key, body=None):
            return client.post(reverse(route, args=[target[key]]), body or {}, format='json')

        if action == 'fiche gérée':
            return client.get(reverse('events-manage-detail', args=[target['draft']]))
        if action == 'bilan':
            return client.get(reverse('events-summary', args=[target['doors']]))
        if action == 'liste gérée':
            return client.get(reverse('events-manage'), **header)
        if action == 'créer':
            return client.post(reverse('events-manage'), {
                'title': 'Nouvel événement', 'description': 'Une autre soirée fictive.', 'city_id': str(self.city.pk),
                'venue_name': 'Salle Exemple', **dates}, format='json', **header)
        if action == 'modifier':
            return client.patch(reverse('events-manage-detail', args=[target['draft']]),
                                {'venue_name': 'Autre salle'}, format='json')
        if action == 'publier':
            return post('events-publish', 'draft')
        if action == 'reporter':
            return post('events-postpone', 'published', dates)
        if action == 'ajouter un type de billet':
            return post('events-ticket-types', 'published', {
                'name': 'Standard', 'price': '10.00', 'currency': 'USD', 'quota': 20})
        if action == 'modifier un type de billet':
            return client.patch(reverse('events-ticket-type-detail', args=[target['doors'], target['kind']]),
                                {'description': 'Porte principale'}, format='json')
        if action == 'annuler':
            return post('events-cancel', 'published', {'message': 'Annulé.'})
        if action == 'scanner':
            return post('events-check-in', 'doors', {'token': target['token']})
        if action == 'vérifier':
            return post('events-verify-ticket', 'doors', {'token': target['token']})
        raise AssertionError(action)

    def check_state(self, state):
        checked = 0
        for action, group in HTTP_ACTIONS.items():
            for actor, expected in zip(ACTORS, HTTP_EXPECTED[group, state], strict=True):
                with self.subTest(action=action, actor=actor), undone():
                    self.assertEqual(http_outcome(self.perform(actor, action)), expected)
                checked += 1
        self.assertEqual(checked, 84)

    def test_active_organization(self):
        self.check_state('ACTIVE')

    def test_publication_block(self):
        make_suspended(self.organization(), measure='PUBLICATION_BLOCK')
        self.check_state('PUBLICATION_BLOCK')

    def test_closing_organization(self):
        make_closing(self.organization())
        self.check_state('CLOSING')

    def test_cancelling_with_sold_tickets_is_kept_from_editors(self):
        """Des billets existent : l'éditeur perd l'annulation (elle ouvre des remboursements), pas le contrôle d'entrée."""
        for actor, expected in (('OWNER', OK), ('ADMIN', OK), ('EDITOR', PERMISSION), ('PROVIDER', OK)):
            target = self.events[CONTEXT_PROVIDER if actor == 'PROVIDER' else CONTEXT_ORGANIZATION]
            with self.subTest(actor=actor), undone():
                response = self.clients[actor].post(reverse('events-cancel', args=[target['doors']]), {}, format='json')
                self.assertEqual(http_outcome(response), expected)


class EventRightsByStateTests(EventRightsBase):
    """CA-1, autres cycles de vie et mesures : 5 rôles et un étranger x 5 contrôles x 13 états."""

    def test_every_other_state(self):
        for state, (preparations, expected) in OTHER_STATES.items():
            with undone():
                for prepare in preparations:
                    prepare(self.organization())
                for action in CONSTANTS:
                    for actor, outcome in zip(MEMBERS, expected[action], strict=True):
                        with self.subTest(state=state, action=action, actor=actor):
                            self.assertEqual(self.authorization(
                                self.users[actor], CONTEXT_ORGANIZATION, self.org.pk, action), outcome)

    def test_provider_and_personal_contexts(self):
        """Le titulaire a tout sur son profil prestataire actif et dans son contexte personnel ; un tiers, rien."""
        provider, stranger = self.users['PROVIDER'], self.users['STRANGER']
        for action in CONSTANTS:
            with self.subTest(action=action):
                self.assertEqual(self.authorization(provider, CONTEXT_PROVIDER, self.provider.pk, action), OK)
                self.assertEqual(self.authorization(stranger, CONTEXT_PROVIDER, self.provider.pk, action), RELATION)
                self.assertEqual(self.authorization(stranger, CONTEXT_USER, stranger.pk, action), OK)
                self.assertEqual(self.authorization(stranger, CONTEXT_USER, provider.pk, action), RELATION)
        ProviderProfile.objects.filter(pk=self.provider.pk).update(status=ProviderProfile.STATUS_ARCHIVED)
        for action in CONSTANTS:
            with self.subTest(action=action, provider='archivé'):
                self.assertEqual(self.authorization(provider, CONTEXT_PROVIDER, self.provider.pk, action), STATE)

    def test_a_sanctioned_account_can_do_nothing(self):
        owner, provider = self.users['OWNER'], self.users['PROVIDER']
        for user in (owner, provider):
            Sanction.objects.create(user=user, sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='x')
        for action in CONSTANTS:
            with self.subTest(action=action):
                self.assertEqual(self.authorization(owner, CONTEXT_ORGANIZATION, self.org.pk, action), SECURITY)
                self.assertEqual(self.authorization(provider, CONTEXT_PROVIDER, self.provider.pk, action), SECURITY)
                self.assertEqual(self.authorization(owner, CONTEXT_USER, owner.pk, action), SECURITY)


class PersonalOrderTests(EventRightsBase):
    """CA-3 : commander un billet ne demande ni organisation ni profil prestataire."""

    def order(self, key):
        target = self.events[CONTEXT_ORGANIZATION]
        return self.client_for(self.users['STRANGER']).post(
            reverse('events-order-create', args=[target['doors']]),
            {'ticket_type_id': str(target['kind']), 'quantity': 1}, format='json', HTTP_IDEMPOTENCY_KEY=key)

    def test_a_personal_account_orders_a_ticket_unless_sanctioned(self):
        response = self.order('personal-order-0001')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual((response.json()['status'], len(response.json()['tickets'])), ('CONFIRMED', 1))
        Sanction.objects.create(
            user=self.users['STRANGER'], sanction_type=Sanction.TYPE_SUSPENSION_TEMPORAIRE, reason='x')
        self.assertEqual(http_outcome(self.order('personal-order-0002')), SECURITY)

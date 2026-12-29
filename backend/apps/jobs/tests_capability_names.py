"""ECA-09-S1 : les emplois ont leurs propres capacités, jamais empruntées ni ouvertes par un plan. Le comportement, action
par action, est dans `tests_capabilities.py`, dont les parcours sont rejoués ici."""
import re
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from apps.identity import services as identity_services
from apps.identity.capabilities import CAPABILITIES
from apps.payments import plans_services
from apps.payments import tests_plans as plans

from . import services
from .models import JobOffer
from .tests_capabilities import L, JobRightsBase, N, O, P, outcome, undone

# Action -> capacités qu'elle exige, TOUTES. Écrit à la main.
NEEDS = {
    'liste': ('job.view_internal',), 'fiche gérée': ('job.view_internal',),
    'créer': ('job.publish',), 'créer un brouillon': ('job.publish',),
    'modifier': ('job.edit',), 'modifier un brouillon': ('job.edit',), 'fermer en modifiant': ('job.edit',),
    'publier': ('job.edit', 'job.publish'), 'rouvrir': ('job.edit', 'job.publish'),
    'brouillon vers fermée': ('job.edit', 'job.publish'),
    'fermer': ('job.withdraw',), 'dépublier': ('job.withdraw',), 'dépublier une offre fermée': ('job.withdraw',),
    'refermer une offre fermée': ('job.withdraw',), 'supprimer': ('job.withdraw',),
    'liste des candidatures': ('job.view_applications',), 'CV': ('job.view_applications',),
    'statut': ('job.manage_applications',),
}
APPLICATION_ONLY = ('CV', 'statut')  # leur refus est le 404 uniforme des candidatures

MANAGER = ['job.edit', 'job.manage_applications', 'job.publish', 'job.view_applications', 'job.view_internal',
           'job.withdraw']
EDITOR = ['job.edit', 'job.publish', 'job.view_internal', 'job.withdraw']
EXPECTED = {'OWNER': MANAGER, 'ADMIN': MANAGER, 'EDITOR': EDITOR, 'ANALYST': ['job.view_internal'], 'MEMBER': []}


class SingleCapabilityTests(JobRightsBase):
    def result(self, actor, action):
        with undone():
            return outcome(self.perform(self.clients[actor], action))

    def test_removing_one_capability_refuses_its_actions_and_no_other(self):
        for capability in sorted({name for names in NEEDS.values() for name in names}):
            with mock.patch.dict(CAPABILITIES, {capability: frozenset()}):
                for action, needed in NEEDS.items():
                    refusal = N if action in APPLICATION_ONLY else P
                    with self.subTest(removed=capability, action=action):
                        self.assertEqual(self.result('OWNER', action), refusal if capability in needed else O)

    def test_withdrawing_alone_only_reduces_the_exposure(self):
        given = {name: CAPABILITIES[name] | {'MEMBER'} for name in ('job.view_internal', 'job.withdraw')}
        with mock.patch.dict(CAPABILITIES, given):
            for action, expected in (
                ('fermer', O), ('dépublier', O), ('supprimer', O), ('refermer une offre fermée', O),
                ('modifier', P), ('fermer en modifiant', P), ('publier', P), ('rouvrir', P),
                ('brouillon vers fermée', P), ('créer', P),
            ):
                with self.subTest(action=action):
                    self.assertEqual(self.result('MEMBER', action), expected)


class FormerMemberTests(JobRightsBase):
    """Quitter l'équipe retire tout, même sur ce qu'on a créé."""

    def revoke(self, role):
        identity_services.revoke_member(self.users['OWNER'], self.org.pk, self.users[role].pk)

    def results(self, role, actions):
        found = {}
        for action in actions:
            with undone():
                found[action] = outcome(self.perform(self.clients[role], action))
        return found

    def test_a_former_editor_loses_the_offer_they_wrote(self):
        JobOffer.objects.filter(pk=self.offers['published']).update(created_by_id=self.users['EDITOR'].pk)
        actions = ('liste', 'fiche gérée', 'modifier', 'fermer', 'supprimer')
        self.assertEqual(self.results('EDITOR', actions), dict.fromkeys(actions, O))
        self.revoke('EDITOR')
        self.assertEqual(self.results('EDITOR', actions), dict.fromkeys(actions, L))

    def test_a_former_administrator_no_longer_reads_a_cv(self):
        actions = ('CV', 'statut')
        self.assertEqual(self.results('ADMIN', actions), dict.fromkeys(actions, O))
        self.revoke('ADMIN')
        self.assertEqual(self.results('ADMIN', actions), dict.fromkeys(actions, N))


class PlanNeutralityTests(plans.PlanBase):
    def job_capabilities(self):
        """Capacités d'emploi réellement servies à chaque rôle (même règle que celle des routes)."""
        served = {}
        for role, user in self.users.items():
            context = next(c for c in identity_services.get_contexts_for_user(user) if c.id == self.org.pk)
            served[role] = [name for name in context.capabilities if name.startswith('job.')]
        return served

    def test_the_highest_plan_changes_no_job_capability(self):
        """Règle 2 : un droit vient d'un rôle, jamais d'un plan payé."""
        self.users = {'OWNER': self.owner, **{role: self.member(role) for role in EXPECTED if role != 'OWNER'}}
        self.assertEqual(self.job_capabilities(), EXPECTED)
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        limits = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)
        self.assertEqual(limits['CAP-ANALYTICS']['level'], 'ADVANCED')  # le plan est bien en vigueur
        self.assertEqual(self.job_capabilities(), EXPECTED)


class OwnCapabilitiesTests(SimpleTestCase):
    def test_the_jobs_code_borrows_no_capability(self):
        sources = [path for path in Path(__file__).parent.rglob('*.py') if not path.name.startswith('tests')]
        self.assertTrue({'services.py', 'views.py', 'presenters.py'} <= {path.name for path in sources})
        borrowed = [
            f'{path.name}:{number}' for path in sources
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
            if re.search(r"""['"](offer|org|contact)\.[a-z_]+['"]""", line)
        ]
        self.assertEqual(borrowed, [])

    def test_the_constants_name_the_job_capabilities(self):
        constants = {name: value for name, value in vars(services).items() if name.startswith('CAP_')}
        self.assertEqual(constants, {
            'CAP_VIEW': 'job.view_internal', 'CAP_CREATE': 'job.publish', 'CAP_EDIT': 'job.edit',
            'CAP_WITHDRAW': 'job.withdraw', 'CAP_VIEW_APPLICATIONS': 'job.view_applications',
            'CAP_MANAGE_APPLICATIONS': 'job.manage_applications',
        })

    def test_the_roles_are_nested(self):
        """Qui modifie peut retirer ; qui agit sur les candidatures les lit ; qui agit voit l'espace interne."""
        self.assertLessEqual(CAPABILITIES['job.edit'], CAPABILITIES['job.withdraw'])
        self.assertLessEqual(CAPABILITIES['job.manage_applications'], CAPABILITIES['job.view_applications'])
        for name, roles in CAPABILITIES.items():
            if name.startswith('job.'):
                with self.subTest(capability=name):
                    self.assertLessEqual(roles, CAPABILITIES['job.view_internal'])

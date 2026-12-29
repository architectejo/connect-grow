"""ECA-11-S1 : les campagnes ont leurs propres capacités, jamais empruntées ni ouvertes par un plan. Le comportement,
action par action, est dans `tests_capabilities.py`, dont les parcours sont rejoués ici."""
import re
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from apps.identity import services as identity_services
from apps.identity.capabilities import CAPABILITIES
from apps.payments import plans_services
from apps.payments import tests_plans as plans

from . import services
from .models import Campaign
from .tests_capabilities import CampaignRightsBase, N, O, P, outcome, undone

# Action -> capacité qu'elle exige. Écrit à la main.
NEEDS = {
    'liste': 'campaign.view_internal', 'fiche gérée': 'campaign.view_internal',
    'créer': 'campaign.publish', 'publier': 'campaign.publish',
    'modifier': 'campaign.edit', 'modifier une campagne active': 'campaign.edit', 'prolonger': 'campaign.edit',
    'reprendre les dons': 'campaign.edit', 'pause et texte': 'campaign.edit',
    'clôturer': 'campaign.withdraw', 'pause seule': 'campaign.withdraw', 'photo retirée seule': 'campaign.withdraw',
    'pause et photo': 'campaign.withdraw',
    'dons reçus': 'campaign.view_donors',
}

MANAGER = ['campaign.edit', 'campaign.publish', 'campaign.view_donors', 'campaign.view_internal', 'campaign.withdraw']
READER = ['campaign.view_internal']
EXPECTED = {'OWNER': MANAGER, 'ADMIN': MANAGER, 'EDITOR': READER, 'ANALYST': READER, 'MEMBER': []}


class SingleCapabilityTests(CampaignRightsBase):
    def result(self, actor, action):
        with undone():
            return outcome(self.perform(self.clients[actor], action))

    def test_removing_one_capability_refuses_its_actions_and_no_other(self):
        for capability in sorted(set(NEEDS.values())):
            with mock.patch.dict(CAPABILITIES, {capability: frozenset()}):
                for action, needed in NEEDS.items():
                    with self.subTest(removed=capability, action=action):
                        self.assertEqual(self.result('OWNER', action), P if capability == needed else O)

    def test_withdrawing_alone_only_reduces_the_exposure(self):
        given = {name: CAPABILITIES[name] | {'MEMBER'} for name in ('campaign.view_internal', 'campaign.withdraw')}
        with mock.patch.dict(CAPABILITIES, given):
            for action, expected in (
                ('clôturer', O), ('pause seule', O), ('photo retirée seule', O), ('pause et photo', O),
                ('pause et texte', P), ('reprendre les dons', P), ('modifier une campagne active', P),
                ('publier', P), ('créer', P), ('dons reçus', P),
            ):
                with self.subTest(action=action):
                    self.assertEqual(self.result('MEMBER', action), expected)


class FormerMemberTests(CampaignRightsBase):
    def test_a_former_administrator_no_longer_reads_the_donations_received(self):
        """Quitter l'équipe retire tout, même sur la campagne qu'on a créée."""
        Campaign.objects.filter(pk=self.campaigns['active']).update(created_by_id=self.users['ADMIN'].pk)
        client = self.clients['ADMIN']
        self.assertEqual(outcome(self.perform(client, 'dons reçus')), O)
        identity_services.revoke_member(self.users['OWNER'], self.org.pk, self.users['ADMIN'].pk)
        self.assertEqual(outcome(self.perform(client, 'dons reçus')), N)


class PlanNeutralityTests(plans.PlanBase):
    def campaign_capabilities(self):
        """Capacités de campagne réellement servies à chaque rôle (même règle que celle des routes)."""
        served = {}
        for role, user in self.users.items():
            context = next(c for c in identity_services.get_contexts_for_user(user) if c.id == self.org.pk)
            served[role] = [name for name in context.capabilities if name.startswith('campaign.')]
        return served

    def test_the_highest_plan_changes_no_campaign_capability(self):
        """Règle 2 : un droit vient d'un rôle, jamais d'un plan payé."""
        self.users = {'OWNER': self.owner, **{role: self.member(role) for role in EXPECTED if role != 'OWNER'}}
        self.assertEqual(self.campaign_capabilities(), EXPECTED)
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        limits = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)
        self.assertEqual(limits['CAP-ANALYTICS']['level'], 'ADVANCED')  # le plan est bien en vigueur
        self.assertEqual(self.campaign_capabilities(), EXPECTED)


class OwnCapabilitiesTests(SimpleTestCase):
    def test_the_campaigns_code_borrows_no_capability(self):
        sources = [path for path in Path(__file__).parent.rglob('*.py') if not path.name.startswith('tests')]
        self.assertTrue({'services.py', 'views.py', 'serializers.py'} <= {path.name for path in sources})
        borrowed = [
            f'{path.name}:{number}' for path in sources
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
            if re.search(r"""['"](offer|org|contact)\.[a-z_]+['"]""", line)
        ]
        self.assertEqual(borrowed, [])

    def test_the_constants_name_the_campaign_capabilities(self):
        constants = {name: value for name, value in vars(services).items() if name.startswith('CAP_')}
        self.assertEqual(constants, {
            'CAP_VIEW': 'campaign.view_internal', 'CAP_CREATE': 'campaign.publish', 'CAP_EDIT': 'campaign.edit',
            'CAP_WITHDRAW': 'campaign.withdraw', 'CAP_VIEW_DONORS': 'campaign.view_donors',
        })

    def test_the_roles_are_nested(self):
        """Qui modifie peut retirer ; qui agit voit l'espace interne."""
        self.assertLessEqual(CAPABILITIES['campaign.edit'], CAPABILITIES['campaign.withdraw'])
        for name, roles in CAPABILITIES.items():
            if name.startswith('campaign.'):
                with self.subTest(capability=name):
                    self.assertLessEqual(roles, CAPABILITIES['campaign.view_internal'])

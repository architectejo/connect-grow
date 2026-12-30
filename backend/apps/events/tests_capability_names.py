"""ECA-06-S3 (CA-4, CA-6) : les événements ont leurs propres capacités, jamais empruntées aux annonces ni ouvertes par un
plan. Le comportement, action par action, est dans `tests_capabilities.py`."""
from pathlib import Path

from django.test import SimpleTestCase

from apps.identity import services as identity_services
from apps.payments import plans_services
from apps.payments import tests_plans as plans

from . import services

MANAGER = ['event.cancel', 'event.check_in', 'event.delete', 'event.edit', 'event.publish', 'event.view_internal']
TEAM_MANAGER = sorted([*MANAGER, 'event.manage_staff'])  # ECA-06-S4 : propriétaire et administrateur seulement
EXPECTED = {'OWNER': TEAM_MANAGER, 'ADMIN': TEAM_MANAGER, 'EDITOR': MANAGER, 'ANALYST': ['event.view_internal'],
            'MEMBER': []}


class PlanNeutralityTests(plans.PlanBase):
    def event_capabilities(self):
        """Capacités d'événements réellement servies à chaque rôle (même règle que celle des routes)."""
        served = {}
        for role, user in self.users.items():
            context = next(c for c in identity_services.get_contexts_for_user(user) if c.id == self.org.pk)
            served[role] = [name for name in context.capabilities if name.startswith('event.')]
        return served

    def test_the_highest_plan_changes_no_event_capability(self):
        """Règle 2 : un droit vient d'un rôle, jamais d'un plan payé."""
        self.users = {'OWNER': self.owner, **{role: self.member(role) for role in EXPECTED if role != 'OWNER'}}
        self.assertEqual(self.event_capabilities(), EXPECTED)
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        limits = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)
        self.assertEqual(limits['CAP-ANALYTICS']['level'], 'ADVANCED')  # le plan est bien en vigueur
        self.assertEqual(self.event_capabilities(), EXPECTED)


class OwnCapabilitiesTests(SimpleTestCase):
    def test_the_events_code_borrows_no_offer_capability(self):
        sources = [path for path in Path(__file__).parent.rglob('*.py') if not path.name.startswith('tests')]
        self.assertTrue({'services.py', 'views.py', 'serializers.py'} <= {path.name for path in sources})
        borrowed = [
            f'{path.name}:{number}' for path in sources
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1) if 'offer.' in line
        ]
        self.assertEqual(borrowed, [])

    def test_the_constants_name_the_event_capabilities(self):
        constants = {name: value for name, value in vars(services).items() if name.startswith('CAP_')}
        self.assertEqual(constants, {
            'CAP_VIEW': 'event.view_internal', 'CAP_CREATE': 'event.publish', 'CAP_EDIT': 'event.edit',
            'CAP_CANCEL': 'event.cancel', 'CAP_CHECK_IN': 'event.check_in', 'CAP_DELETE': 'event.delete',
            'CAP_MANAGE_STAFF': 'event.manage_staff',
        })

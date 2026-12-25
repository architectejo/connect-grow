"""Une seule vérité sur la limite effective (ECA-03-S, A3 et I1) : le récapitulatif (`GET /entitlements/summary/`) et
la passerelle (`has_room`, résolveur `_resolve_limit`) lisent la même décision (`plans_services._decide`). Une ligne
mal saisie décisive est traitée comme une ligne absente (échec ouvert, ADR 0012 D1) : `limit` nul, `unlimited` faux,
`enforced` faux dans le récapitulatif, passage libre à la passerelle, signalement par `payments.W001`."""
from unittest import mock

from apps.platform_core import quotas

from . import plans_services
from .models import Product, ProductVersionCapability
from .tests_plans import PlanBase

SUMMARY = '/api/v1/entitlements/summary/'
ORG = 'ORGANIZATION'
CAP_PUB = 'CAP-PUB-LISTING'
LOGGER = 'apps.payments.plans_services'


def free_line(code=CAP_PUB):
    return ProductVersionCapability.objects.filter(version__product__code='FREE', capability__code=code)


def pro_line(code=CAP_PUB):
    return ProductVersionCapability.objects.filter(version__product__code='PLAN_PRO_DEMO', capability__code=code)


class SummaryAndGatewayAgreeTests(PlanBase):
    def setUp(self):
        super().setUp()
        reported = mock.patch.object(plans_services, '_REPORTED_CONFIGURATION_ERRORS', set())
        reported.start()
        self.addCleanup(reported.stop)

    def summary_item(self, code=CAP_PUB):
        response = self.client_for(self.owner).get(SUMMARY, **self.org_headers())
        self.assertEqual(response.status_code, 200, response.content)
        return {c['code']: c for c in response.json()['capabilities']}.get(code)

    def gateway(self, used, code=CAP_PUB):
        return quotas.has_room(ORG, self.org.pk, code, used=used)

    def assert_same_answer(self, item, code=CAP_PUB, used_values=(0, 9, 10, 49, 50, 10_000)):
        """Le récapitulatif annonce un blocage exactement quand la passerelle bloque."""
        for used in used_values:
            with self.subTest(used=used):
                applies = item is not None and item['enforced'] and not item['unlimited'] and item['limit'] is not None
                expected = not applies or used + 1 <= item['limit']
                self.assertEqual(self.gateway(used, code), expected)

    def test_missing_line(self):
        ProductVersionCapability.objects.filter(capability__code=CAP_PUB).delete()
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assertTrue(self.gateway(10_000))
        item = self.summary_item()
        self.assertIsNone(item)  # aucune limite annoncée
        self.assert_same_answer(item)

    def test_malformed_line_on_the_free_baseline(self):
        free_line().update(limit_int=None, unlimited=False)
        item = self.summary_item()
        self.assertEqual((item['limit'], item['unlimited'], item['enforced']), (None, False, False))
        self.assertEqual((item['ui_state'], item['remaining'], item['over_limit']), ('FREE', None, False))
        self.assertIs(item['upgrade_available'], False)  # limite indéterminée : rien à proposer
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assertTrue(self.gateway(10_000))
        self.assert_same_answer(item)
        self.assertTrue(any(f"{CAP_PUB} sans limite ni « illimité » (FREE v" in problem
                            for problem in plans_services.quota_configuration_problems()))

    def test_malformed_line_on_an_active_paid_plan(self):
        self.pay_and_activate()
        pro_line().update(limit_int=None, unlimited=False)
        item = self.summary_item()
        # Avant ECA-03-S : `limit` 10 (le socle) et `enforced` vrai, alors que la passerelle laissait passer.
        self.assertEqual((item['limit'], item['unlimited'], item['enforced']), (None, False, False))
        self.assertEqual(item['ui_state'], 'INCLUDED')
        self.assertEqual(item['source']['product_code'], 'PLAN_PRO_DEMO')
        self.assertIs(item['upgrade_available'], False)  # alors que PLAN_PREMIUM_DEMO offre l'illimité
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assertTrue(self.gateway(10_000))
        self.assert_same_answer(item)
        Product.objects.filter(code='PLAN_PRO_DEMO').update(is_demo=False)  # hors démonstration : dans la portée
        self.assertTrue(any(f"{CAP_PUB} sans limite ni « illimité » (PLAN_PRO_DEMO" in problem
                            for problem in plans_services.quota_configuration_problems()))

    def test_malformed_baseline_with_a_valid_paid_line_applies_the_paid_line(self):
        self.pay_and_activate()
        free_line().update(limit_int=None, unlimited=False)
        item = self.summary_item()
        self.assertEqual((item['limit'], item['enforced'], item['source']['product_code']), (50, True, 'PLAN_PRO_DEMO'))
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assertTrue(self.gateway(49))
        self.assertFalse(self.gateway(50))
        self.assert_same_answer(item)

    def test_malformed_baseline_never_hides_a_paid_line_of_the_same_rank(self):
        # Une ligne mal saisie compte comme absente, même à rang égal (limite 0 d'un plan payé).
        self.pay_and_activate()
        free_line().update(limit_int=None, unlimited=False)
        pro_line().update(limit_int=0)
        item = self.summary_item()
        self.assertEqual((item['limit'], item['enforced']), (0, True))
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assertFalse(self.gateway(0))
        self.assert_same_answer(item)

    def test_a_valid_unlimited_line_wins_over_a_malformed_paid_line(self):
        free_line().update(limit_int=None, unlimited=True)
        self.pay_and_activate()
        pro_line().update(limit_int=None, unlimited=False)
        item = self.summary_item()
        self.assertEqual((item['limit'], item['unlimited'], item['enforced']), (None, True, True))
        self.assertEqual(item['ui_state'], 'FREE')  # la ligne illimitée du socle
        with self.assertLogs(LOGGER, level='ERROR'):  # la ligne mal saisie reste signalée
            self.assertEqual(quotas.get_limit(ORG, self.org.pk, CAP_PUB),
                             quotas.Limit(limit=None, unlimited=True, provisional=item['provisional']))
        self.assert_same_answer(item)

    def test_unlimited(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        item = self.summary_item()
        self.assertEqual((item['limit'], item['unlimited'], item['enforced']), (None, True, True))
        self.assertTrue(self.gateway(10_000))
        self.assert_same_answer(item)

    def test_figure(self):
        item = self.summary_item()
        self.assertEqual((item['limit'], item['unlimited'], item['enforced']), (10, False, True))
        self.assertTrue(self.gateway(9))
        self.assertFalse(self.gateway(10))
        self.assert_same_answer(item)
        self.pay_and_activate()
        item = self.summary_item()
        self.assertEqual(item['limit'], 50)
        self.assert_same_answer(item)

    def test_team_capability_agrees_too(self):
        free_line('CAP-TEAM-MEMBER').update(limit_int=None, unlimited=False)
        item = self.summary_item('CAP-TEAM-MEMBER')
        self.assertEqual((item['limit'], item['enforced']), (None, False))
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assert_same_answer(item, 'CAP-TEAM-MEMBER', used_values=(3, 1000))

    def test_summary_and_resolver_read_the_same_decision(self):
        with mock.patch.object(plans_services, '_decide', wraps=plans_services._decide) as decide:
            plans_services.get_effective_limits(ORG, self.org.pk, codes={CAP_PUB}, with_usage=False)
            self.assertEqual(decide.call_count, 1)
            plans_services._resolve_limit(ORG, self.org.pk, CAP_PUB)
            self.assertEqual(decide.call_count, 2)

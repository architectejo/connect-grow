"""Socle des quotas (ECA-03 Q1) : résolveur, interrupteur, `used` des membres, champs du récapitulatif, contrôle de
production, frontières. Les points d'application (offres, équipe, crédits) sont testés dans leurs propres tâches."""
from unittest import mock

from django.core.checks import registry as checks_registry
from django.test import override_settings

from apps.identity.models import Membership
from apps.platform_core import quotas

from . import plans_services
from .models import Capability, EntitlementsSettings, ProductVersionCapability
from .tests_plans import PlanBase

SUMMARY = '/api/v1/entitlements/summary/'
ORG = 'ORGANIZATION'


class ResolverTests(PlanBase):
    def test_resolver_is_registered_and_reads_the_free_baseline(self):
        resolved = quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING')
        self.assertEqual((resolved.limit, resolved.unlimited, resolved.provisional), (10, False, True))
        self.assertTrue(resolved.upgrade_available)  # un plan vendable offre davantage

    def test_ensure_room_denies_at_the_limit_with_exact_body(self):
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10)
        self.assertEqual(raised.exception.extra['entitlement'], {
            'capability': 'CAP-PUB-LISTING', 'reason': 'limit_reached', 'limit': 10, 'used': 10,
            'upgrade_available': True})
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=9)

    def test_paid_plan_raises_the_limit_at_once(self):
        self.pay_and_activate()
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10)
        with self.assertRaises(quotas.EntitlementDenied):
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=50)

    def test_switch_off_lets_everything_pass(self):
        EntitlementsSettings.objects.update_or_create(
            pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False})
        self.assertIsNone(quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING'))
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_enforcement_is_on_by_default(self):
        self.assertTrue(EntitlementsSettings.get_solo().enforce_quotas)

    def test_missing_limit_line_lets_it_pass(self):
        ProductVersionCapability.objects.filter(capability__code='CAP-PUB-LISTING').delete()
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_unknown_capability_and_non_count_capability_pass(self):
        quotas.ensure_room(ORG, self.org.pk, 'CAP-INCONNUE', used=10_000)
        quotas.ensure_room(ORG, self.org.pk, 'CAP-ANALYTICS', used=10_000)  # niveau, pas un compte

    def test_unlimited_plan_never_denies(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_no_upgrade_when_best_plan_is_already_held(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        self.assertFalse(quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING').upgrade_available)

    def test_team_capability_does_not_apply_to_personal_context(self):
        self.assertIsNone(quotas.get_limit('USER', self.owner.pk, 'CAP-TEAM-MEMBER'))
        quotas.ensure_room('USER', self.owner.pk, 'CAP-TEAM-MEMBER', used=10_000)

    def test_organization_plan_does_not_benefit_other_contexts(self):
        self.pay_and_activate()
        self.assertEqual(quotas.get_limit('USER', self.owner.pk, 'CAP-PUB-LISTING').limit, 10)


class SummaryContractTests(PlanBase):
    def get(self, user=None):
        return self.client_for(user or self.owner).get(SUMMARY, **self.org_headers()).json()

    def caps(self, body):
        return {c['code']: c for c in body['capabilities']}

    def test_team_usage_counts_active_members_owner_included(self):
        self.member('EDITOR')
        revoked = self.member('ANALYST')
        Membership.objects.filter(user=revoked).update(status='REVOKED')
        team = self.caps(self.get())['CAP-TEAM-MEMBER']
        self.assertEqual((team['used'], team['limit'], team['remaining']), (2, 3, 1))
        self.assertFalse(team['over_limit'])

    def test_team_limit_reached_state(self):
        self.member('EDITOR')
        self.member('ANALYST')
        team = self.caps(self.get())['CAP-TEAM-MEMBER']
        self.assertEqual((team['used'], team['ui_state'], team['remaining']), (3, 'LIMIT_REACHED', 0))

    def test_new_fields_present_old_ones_unchanged(self):
        body = self.get()
        for item in body['capabilities']:
            for key in ('code', 'label', 'limit_type', 'limit', 'unlimited', 'level', 'used', 'remaining', 'over_limit',
                        'ui_state', 'provisional', 'upgrade_available', 'resets_at', 'enforced'):
                self.assertIn(key, item)
            self.assertIs(item['enforced'], True)
            self.assertIsInstance(item['upgrade_available'], bool)
        self.assertEqual(set(body), {'holder', 'scope', 'capabilities', 'current_entitlements'})

    def test_enforced_false_when_switched_off(self):
        EntitlementsSettings.objects.update_or_create(
            pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False})
        self.assertTrue(all(c['enforced'] is False for c in self.get()['capabilities']))

    def test_upgrade_available_is_exact(self):
        caps = self.caps(self.get())
        self.assertTrue(caps['CAP-PUB-LISTING']['upgrade_available'])
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        caps = self.caps(self.get())
        self.assertFalse(caps['CAP-PUB-LISTING']['upgrade_available'])

    def test_resets_at_is_the_expiry_of_the_entitlement_for_credits_only(self):
        self.assertIsNone(self.caps(self.get())['CAP-PROMO-CREDIT']['resets_at'])
        self.pay_and_activate()
        body = self.get()
        caps = self.caps(body)
        self.assertEqual(caps['CAP-PROMO-CREDIT']['resets_at'], body['current_entitlements'][0]['expires_at'])
        self.assertIsNone(caps['CAP-PUB-LISTING']['resets_at'])

    def test_limited_scope_exposes_new_fields_without_plan_or_price(self):
        editor = self.member('EDITOR')
        self.pay_and_activate()
        limited = self.get(editor)
        self.assertEqual(limited['scope'], 'limited')
        self.assertIsNotNone(self.caps(limited)['CAP-PROMO-CREDIT']['resets_at'])
        self.assertNotIn('PLAN_PRO_DEMO', str(limited))
        self.assertNotIn('source', str(limited))


class OrderAndBoundaryTests(PlanBase):
    def test_gateway_signature_receives_no_plan_or_price(self):
        import inspect
        for name in inspect.signature(quotas.ensure_room).parameters:
            for word in ('plan', 'price', 'entitlement', 'product'):
                self.assertNotIn(word, name)

    def test_gateway_does_not_import_other_domains(self):
        import ast
        tree = ast.parse(open(quotas.__file__, encoding='utf-8').read())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotRegex(node.module, r'^apps\.(payments|marketplace|identity)')

    def test_a_denied_permission_is_never_a_quota_denial(self):
        # Rôle sans droit de facturation : refus de permission (code existant), jamais DENY_ENTITLEMENT.
        editor = self.member('EDITOR')
        response = self.buy(user=editor)
        self.assertEqual(response.status_code, 403)
        self.assertNotEqual(response.json()['code'], quotas.DENY_ENTITLEMENT)


class ProductionCheckTests(PlanBase):
    def run_check(self):
        from .quota_checks import check_provisional_quotas
        return check_provisional_quotas(None)

    def test_silent_outside_production(self):
        self.assertEqual(self.run_check(), [])

    def test_warns_in_production_while_a_limit_is_provisional(self):
        with mock.patch('apps.payments.conf.environment', return_value='production'):
            warnings = self.run_check()
        self.assertEqual([w.id for w in warnings], ['payments.W002'])
        self.assertIn('CAP-PUB-LISTING', warnings[0].msg)

    def test_silent_in_production_once_validated_or_switched_off(self):
        with mock.patch('apps.payments.conf.environment', return_value='production'):
            EntitlementsSettings.objects.update_or_create(
                pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False})
            self.assertEqual(self.run_check(), [])
            EntitlementsSettings.objects.update(enforce_quotas=True)
            ProductVersionCapability.objects.update(is_provisional=False)
            self.assertEqual(self.run_check(), [])

    def test_check_is_registered(self):
        names = {c.__name__ for c in checks_registry.registry.registered_checks}
        self.assertIn('check_provisional_quotas', names)

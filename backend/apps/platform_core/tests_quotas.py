"""Passerelle des quotas (ECA-03 Q1, ADR 0012) : échec ouvert, calcul du refus, corps d'erreur neutre."""
import json
import re

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from . import quotas
from .testing import quota_resolver, quota_unlimited

HOLDER = ('ORGANIZATION', '00000000-0000-0000-0000-000000000001')
CAP = 'CAP-PUB-LISTING'


class GatewayTests(SimpleTestCase):
    def setUp(self):
        self.registered = (quotas._resolver, quotas._upgrade_resolver)
        swap = quota_resolver(None)  # aucun résolveur ; celui de `payments` est restauré à la fin du test
        swap.__enter__()
        self.addCleanup(swap.__exit__, None, None, None)

    def resolver(self, limit, upgrade=None):
        quotas._resolver, quotas._upgrade_resolver = (lambda *a: limit), upgrade

    def test_without_resolver_everything_passes(self):
        quotas.ensure_room(*HOLDER, CAP, used=10_000)
        self.assertTrue(quotas.has_room(*HOLDER, CAP, used=10_000))

    def test_missing_limit_line_passes(self):
        self.resolver(None)
        quotas.ensure_room(*HOLDER, CAP, used=10_000)

    def test_unlimited_passes(self):
        self.resolver(quotas.Limit(limit=None, unlimited=True))
        quotas.ensure_room(*HOLDER, CAP, used=10_000)

    def test_a_limit_without_value_fails_open(self):
        # Ligne mal saisie (ni limite ni illimité) : jamais de blocage (contrat point 5, docstring de `Limit`).
        self.resolver(quotas.Limit(limit=None, unlimited=False))
        quotas.ensure_room(*HOLDER, CAP, used=10_000)
        self.assertTrue(quotas.has_room(*HOLDER, CAP, used=10_000))

    def test_room_left_passes_and_last_seat_passes(self):
        self.resolver(quotas.Limit(limit=10))
        quotas.ensure_room(*HOLDER, CAP, used=0)
        quotas.ensure_room(*HOLDER, CAP, used=9)

    def test_at_limit_is_denied_with_figures(self):
        self.resolver(quotas.Limit(limit=10), upgrade=lambda *a: True)
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(*HOLDER, CAP, used=10)
        self.assertEqual(raised.exception.extra['entitlement'], {
            'capability': CAP, 'reason': 'limit_reached', 'limit': 10, 'used': 10, 'upgrade_available': True})

    def test_over_limit_is_denied_and_adding_counts(self):
        self.resolver(quotas.Limit(limit=10))
        with self.assertRaises(quotas.EntitlementDenied):
            quotas.ensure_room(*HOLDER, CAP, used=12)
        with self.assertRaises(quotas.EntitlementDenied):
            quotas.ensure_room(*HOLDER, CAP, used=8, adding=3)
        quotas.ensure_room(*HOLDER, CAP, used=8, adding=2)

    def test_adding_zero_never_checks(self):
        calls = []
        quotas._resolver = lambda *a: calls.append(a)
        quotas.ensure_room(*HOLDER, CAP, used=99, adding=0)
        self.assertTrue(quotas.has_room(*HOLDER, CAP, used=99, adding=0))
        self.assertEqual(calls, [])  # un `adding` négatif est refusé (A1) : `tests_quota_guards`

    def test_upgrade_hook_is_called_only_on_denial_with_the_blocking_limit(self):
        calls = []
        limit = quotas.Limit(limit=10)
        self.resolver(limit, upgrade=lambda *a: calls.append(a) or False)
        quotas.ensure_room(*HOLDER, CAP, used=9)
        self.assertFalse(quotas.has_room(*HOLDER, CAP, used=10_000))
        self.assertEqual(calls, [])  # ni le passage ni `has_room` ne le consultent
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(*HOLDER, CAP, used=10)
        self.assertEqual(calls, [(*HOLDER, CAP, limit)])
        self.assertIs(raised.exception.extra['entitlement']['upgrade_available'], False)

    def test_without_upgrade_hook_upgrade_is_false(self):
        self.resolver(quotas.Limit(limit=1))
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(*HOLDER, CAP, used=1)
        self.assertIs(raised.exception.extra['entitlement']['upgrade_available'], False)

    def test_has_room_mirrors_ensure_room_without_raising(self):
        self.resolver(quotas.Limit(limit=3))
        self.assertTrue(quotas.has_room(*HOLDER, CAP, used=2))
        self.assertFalse(quotas.has_room(*HOLDER, CAP, used=3))
        self.assertFalse(quotas.has_room(*HOLDER, CAP, used=1, adding=3))

    def test_used_and_adding_must_be_integers(self):
        self.resolver(quotas.Limit(limit=10))
        for bad in (None, '3', 2.0, True):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                quotas.ensure_room(*HOLDER, CAP, used=bad)
        with self.assertRaises(TypeError):
            quotas.has_room(*HOLDER, CAP, used=1, adding=None)

    def test_a_registered_resolver_cannot_be_replaced_nor_removed(self):
        def first(*a):
            return None

        quotas.register_limit_resolver(first)
        quotas.register_limit_resolver(first)  # même fonction (`ready()` rejoué) : sans effet
        with self.assertRaises(RuntimeError):
            quotas.register_limit_resolver(lambda *a: None)
        with self.assertRaises(TypeError):
            quotas.register_limit_resolver(None)  # aucun retrait hors de `platform_core.testing.quota_resolver`
        self.assertIs(quotas._resolver, first)

    def test_the_registered_resolver_is_the_one_of_payments_and_the_helper_restores_it(self):
        resolver, upgrade = self.registered
        self.assertEqual((resolver.__module__, resolver.__name__), ('apps.payments.plans_services', '_resolve_limit'))
        self.assertEqual(upgrade.__name__, '_upgrade_on_denial')
        with quota_resolver(lambda *a: quotas.Limit(limit=1)):
            self.assertFalse(quotas.has_room(*HOLDER, CAP, used=1))
        self.assertIsNone(quotas._resolver)  # état du bloc ouvert par `setUp`, restauré à l'identique

    def test_quota_unlimited_neutralizes_only_the_listed_capability(self):
        with quota_resolver(lambda *a: quotas.Limit(limit=1)):
            with quota_unlimited(CAP):
                self.assertTrue(quotas.has_room(*HOLDER, CAP, used=1))
                self.assertFalse(quotas.has_room(*HOLDER, 'CAP-AUTRE', used=1))
            self.assertFalse(quotas.has_room(*HOLDER, CAP, used=1))  # restauré à la sortie

    def test_error_body_is_neutral_and_exact(self):
        class Boom(APIView):
            authentication_classes = []
            permission_classes = []

            def get(self, request):
                raise quotas.EntitlementDenied(CAP, limit=10, used=10, upgrade_available=False)

        request = APIRequestFactory().get('/x')
        response = Boom.as_view()(request)
        self.assertEqual(response.status_code, 403)
        body = json.loads(json.dumps(response.data))
        self.assertEqual(set(body), {'detail', 'code', 'entitlement'})
        self.assertEqual(body['code'], 'DENY_ENTITLEMENT')
        self.assertEqual(set(body['entitlement']), {'capability', 'reason', 'limit', 'used', 'upgrade_available'})
        self.assertRegex(body['detail'], r'formule')
        # ADR 0012 D7 : texte générique, sans chiffres ; le front fabrique le sien depuis `entitlement`.
        self.assertIsNone(re.search(r'[@\d]|PLAN|prix|\$', body['detail']))

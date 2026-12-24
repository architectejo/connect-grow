"""Passerelle des quotas (ECA-03 Q1, ADR 0012) : échec ouvert, calcul du refus, corps d'erreur neutre."""
import json
import re

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView


from . import quotas

HOLDER = ('ORGANIZATION', '00000000-0000-0000-0000-000000000001')
CAP = 'CAP-PUB-LISTING'


class GatewayTests(SimpleTestCase):
    def setUp(self):
        self._saved = quotas._resolver
        self.addCleanup(quotas.register_limit_resolver, self._saved)

    def resolver(self, limit):
        quotas.register_limit_resolver(lambda *a: limit)

    def test_without_resolver_everything_passes(self):
        quotas.register_limit_resolver(None)
        quotas.ensure_room(*HOLDER, CAP, used=10_000)

    def test_missing_limit_line_passes(self):
        self.resolver(None)
        quotas.ensure_room(*HOLDER, CAP, used=10_000)

    def test_unlimited_passes(self):
        self.resolver(quotas.Limit(limit=None, unlimited=True))
        quotas.ensure_room(*HOLDER, CAP, used=10_000)

    def test_room_left_passes_and_last_seat_passes(self):
        self.resolver(quotas.Limit(limit=10))
        quotas.ensure_room(*HOLDER, CAP, used=0)
        quotas.ensure_room(*HOLDER, CAP, used=9)

    def test_at_limit_is_denied_with_figures(self):
        self.resolver(quotas.Limit(limit=10, upgrade_available=True))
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
        quotas.register_limit_resolver(lambda *a: calls.append(a))
        quotas.ensure_room(*HOLDER, CAP, used=99, adding=0)
        self.assertEqual(calls, [])

    def test_gateway_never_counts_by_itself(self):
        import inspect
        self.assertIn('used', inspect.signature(quotas.ensure_room).parameters)
        self.assertNotIn('import', inspect.getsource(quotas.ensure_room))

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
        self.assertIsNone(re.search(r'[@\d]|PLAN|prix|\$', body['detail']))

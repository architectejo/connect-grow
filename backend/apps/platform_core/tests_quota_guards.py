"""Gardes de la passerelle des quotas (ECA-03-S, suites de recette et de relecture de Q1) : valeurs négatives refusées
(A1), enregistrement unique du résolveur ET de son crochet `upgrade` (A2), utilitaire de substitution réservé aux tests
et jamais importé par l'application (V4)."""
import ast
import os
import re

from django.test import SimpleTestCase, override_settings

from . import quotas
from .testing import quota_resolver

HOLDER = ('ORGANIZATION', '00000000-0000-0000-0000-000000000001')
CAP = 'CAP-PUB-LISTING'
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Code de l'application : les paquets `apps` et `backend`, les scripts et `manage.py` (jamais `media/` ni la base).
SCANNED = ('apps', 'backend', 'scripts', 'manage.py')
TESTING_HELPERS = 'apps/platform_core/testing.py'  # seul module autorisé à substituer le résolveur


class _GatewayTestCase(SimpleTestCase):
    def setUp(self):
        swap = quota_resolver(None)  # aucun résolveur ; celui de `payments` est restauré à la fin du test
        swap.__enter__()
        self.addCleanup(swap.__exit__, None, None, None)


class NegativeCountsTests(_GatewayTestCase):
    """A1 : `used` ou `adding` négatif est une erreur de l'appelant, comme un type faux (il ouvrirait le quota)."""

    def test_negative_used_is_refused_even_at_a_zero_limit(self):
        quotas._resolver = lambda *a: quotas.Limit(limit=0)
        for fn in (quotas.ensure_room, quotas.has_room):
            with self.subTest(fn=fn.__name__), self.assertRaises(ValueError):
                fn(*HOLDER, CAP, used=-1, adding=1)

    def test_negative_adding_is_refused(self):
        quotas._resolver = lambda *a: quotas.Limit(limit=10)
        for fn in (quotas.ensure_room, quotas.has_room):
            with self.subTest(fn=fn.__name__), self.assertRaises(ValueError):
                fn(*HOLDER, CAP, used=0, adding=-1)

    def test_negative_values_are_refused_without_resolver_and_without_reading_it(self):
        calls = []
        quotas._resolver = None
        for kwargs in ({'used': -5}, {'used': 0, 'adding': -1}, {'used': -1, 'adding': 0}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    quotas.ensure_room(*HOLDER, CAP, **kwargs)
                with self.assertRaises(ValueError):
                    quotas.has_room(*HOLDER, CAP, **kwargs)
        quotas._resolver = lambda *a: calls.append(a)
        with self.assertRaises(ValueError):
            quotas.ensure_room(*HOLDER, CAP, used=-1)
        self.assertEqual(calls, [])  # refusé avant toute lecture de la limite

    def test_a_wrong_type_is_still_a_type_error(self):
        for kwargs in ({'used': -1.0}, {'used': '-1'}, {'used': 1, 'adding': -1.0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(TypeError):
                quotas.ensure_room(*HOLDER, CAP, **kwargs)

    def test_zero_values_stay_valid(self):
        quotas._resolver = lambda *a: quotas.Limit(limit=1)
        quotas.ensure_room(*HOLDER, CAP, used=0)
        quotas.ensure_room(*HOLDER, CAP, used=0, adding=0)
        self.assertTrue(quotas.has_room(*HOLDER, CAP, used=5, adding=0))


class SingleRegistrationTests(_GatewayTestCase):
    """A2 : une fois posé, le couple (résolveur, crochet `upgrade`) n'est ni remplacé ni effacé."""

    @staticmethod
    def resolver(*args):
        return quotas.Limit(limit=1)

    @staticmethod
    def hook(*args):
        return True

    @staticmethod
    def other_hook(*args):
        return False

    def test_the_upgrade_hook_cannot_be_removed_nor_replaced(self):
        quotas.register_limit_resolver(self.resolver, upgrade=self.hook)
        for upgrade in (None, self.other_hook):
            with self.subTest(upgrade=upgrade), self.assertRaises(RuntimeError):
                quotas.register_limit_resolver(self.resolver, upgrade=upgrade)
        self.assertIs(quotas._upgrade_resolver, self.hook)
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(*HOLDER, CAP, used=1)
        self.assertIs(raised.exception.extra['entitlement']['upgrade_available'], True)

    def test_a_hook_cannot_be_added_afterwards(self):
        quotas.register_limit_resolver(self.resolver)
        with self.assertRaises(RuntimeError):
            quotas.register_limit_resolver(self.resolver, upgrade=self.hook)
        self.assertIsNone(quotas._upgrade_resolver)

    def test_the_same_pair_can_be_registered_again(self):
        quotas.register_limit_resolver(self.resolver, upgrade=self.hook)
        quotas.register_limit_resolver(self.resolver, upgrade=self.hook)  # `AppConfig.ready()` rejoué
        self.assertEqual((quotas._resolver, quotas._upgrade_resolver), (self.resolver, self.hook))

    def test_another_resolver_is_still_refused(self):
        quotas.register_limit_resolver(self.resolver, upgrade=self.hook)
        with self.assertRaises(RuntimeError):
            quotas.register_limit_resolver(lambda *a: None, upgrade=self.hook)
        self.assertIs(quotas._resolver, self.resolver)

    def test_a_hook_must_be_callable(self):
        with self.assertRaises(TypeError):
            quotas.register_limit_resolver(self.resolver, upgrade='oui')
        self.assertIsNone(quotas._resolver)

    def test_the_test_helper_can_still_set_then_remove_a_resolver(self):
        quotas.register_limit_resolver(self.resolver, upgrade=self.hook)
        with quota_resolver(None):
            self.assertIsNone(quotas._resolver)
            self.assertIsNone(quotas._upgrade_resolver)
        with quota_resolver(lambda *a: None, upgrade=None):
            quotas.ensure_room(*HOLDER, CAP, used=10_000)
        self.assertEqual((quotas._resolver, quotas._upgrade_resolver), (self.resolver, self.hook))


class TestingHelperGuardTests(SimpleTestCase):
    """V4 : hors du lanceur de tests, l'utilitaire refuse de servir, avant toute substitution."""

    @override_settings(TESTING=False)
    def test_quota_resolver_refuses_outside_tests(self):
        before = (quotas._resolver, quotas._upgrade_resolver)
        with self.assertRaises(RuntimeError) as raised:
            quota_resolver(None)
        self.assertIn('réservé aux tests', str(raised.exception))
        self.assertEqual((quotas._resolver, quotas._upgrade_resolver), before)

    def test_quota_resolver_works_under_the_test_runner(self):
        before = (quotas._resolver, quotas._upgrade_resolver)
        with quota_resolver(None):
            self.assertIsNone(quotas._resolver)
        self.assertEqual((quotas._resolver, quotas._upgrade_resolver), before)


TESTING_MODULE = re.compile(r'^(apps\.)?platform_core\.testing(\.|$)')
RESOLVER_ATTRIBUTES = frozenset({'_resolver', '_upgrade_resolver'})
RESOLVER_PATH = re.compile(r'(^|\.)quotas\._(upgrade_)?resolver$')


def _package_of(relative_path):
    parts = os.path.dirname(relative_path).replace(os.sep, '/').split('/')
    return [part for part in parts if part]


def _imported_targets(relative_path, tree):
    """Modules visés par les imports (absolus, relatifs, dynamiques) et chaînes `apps.…` du fichier."""
    package = _package_of(relative_path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ''
            if node.level:
                base = package[:len(package) - (node.level - 1)]
                module = '.'.join(base + ([node.module] if node.module else []))
            yield module
            yield from (f'{module}.{alias.name}' for alias in node.names)
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
            if name in ('import_module', '__import__', 'import_string') and isinstance(node.args[0].value, str):
                yield node.args[0].value
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith('apps.'):
            yield node.value


def _resolver_writes(tree):
    """Écritures du résolveur de la passerelle : affectation d'un attribut `_resolver` / `_upgrade_resolver`,
    `setattr(…, '_resolver', …)`, `patch.object(…, '_resolver', …)` ou `patch('…quotas._resolver')`."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for item in ast.walk(target):
                    if isinstance(item, ast.Attribute) and item.attr in RESOLVER_ATTRIBUTES:
                        yield f'{item.attr} (affectation, ligne {node.lineno})'
        elif isinstance(node, ast.Call):
            name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
            constants = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if name in ('setattr', 'object') and RESOLVER_ATTRIBUTES & set(constants):
                yield f'{name} (ligne {node.lineno})'
            if name == 'patch' and any(RESOLVER_PATH.search(c) for c in constants):
                yield f'patch (ligne {node.lineno})'


def _application_sources():
    """`(chemin relatif, arbre)` de chaque module de l'application, hors tests (`tests*.py`, dossiers `tests`)."""
    for entry in SCANNED:
        path = os.path.join(BACKEND_DIR, entry)
        if os.path.isfile(path):
            candidates = [path]
        else:
            candidates = []
            for root, dirs, files in os.walk(path):
                dirs[:] = [d for d in dirs if d not in ('__pycache__', 'tests')]
                candidates += [os.path.join(root, name) for name in files if name.endswith('.py')]
        for candidate in candidates:
            if os.path.basename(candidate).startswith('tests'):
                continue
            with open(candidate, encoding='utf-8') as handle:
                tree = ast.parse(handle.read())
            yield os.path.relpath(candidate, BACKEND_DIR).replace(os.sep, '/'), tree


class TestingHelpersStayInTestsTests(SimpleTestCase):
    """V4 : aucun module hors `tests*` n'importe `platform_core.testing` ni n'écrit le résolveur de la passerelle (seul
    `platform_core.testing` le fait, pour les tests)."""

    def test_no_application_module_imports_the_testing_helpers(self):
        offenders, scanned = [], 0
        for path, tree in _application_sources():
            scanned += 1
            offenders += [f'{path}: {target}' for target in _imported_targets(path, tree)
                          if TESTING_MODULE.match(target)]
        self.assertGreater(scanned, 100)  # l'arborescence a bien été lue
        self.assertEqual(offenders, [])

    def test_no_application_module_writes_the_gateway_resolver(self):
        offenders = []
        for path, tree in _application_sources():
            if path != TESTING_HELPERS:
                offenders += [f'{path}: {write}' for write in _resolver_writes(tree)]
        self.assertEqual(offenders, [])

    def test_the_helper_module_itself_is_seen_as_writing_the_resolver(self):
        sources = dict(_application_sources())
        self.assertTrue(list(_resolver_writes(sources[TESTING_HELPERS])))

    def test_the_scanners_see_every_form(self):
        path = 'apps/marketplace/services.py'
        for line in (
            "import apps.platform_core.testing",
            "from apps.platform_core.testing import quota_resolver",
            "from apps.platform_core import testing",
            "from ..platform_core import testing",
            "from ..platform_core.testing import quota_resolver",
            "importlib.import_module('apps.platform_core.testing')",
            "TARGET = 'apps.platform_core.testing.quota_resolver'",
        ):
            with self.subTest(line=line):
                self.assertTrue([t for t in _imported_targets(path, ast.parse(line)) if TESTING_MODULE.match(t)])
        for line in ("from .testing import quota_resolver", "from . import testing"):
            with self.subTest(line=line):
                found = _imported_targets('apps/platform_core/services.py', ast.parse(line))
                self.assertTrue([t for t in found if TESTING_MODULE.match(t)])
        for line in (
            "quotas._resolver = None",
            "quotas._resolver, quotas._upgrade_resolver = fn, hook",
            "setattr(quotas, '_upgrade_resolver', None)",
            "mock.patch.object(quotas, '_resolver', None)",
            "mock.patch('apps.platform_core.quotas._resolver', None)",
        ):
            with self.subTest(line=line):
                self.assertTrue(list(_resolver_writes(ast.parse(line))))
        harmless = ast.parse("from apps.platform_core import quotas\nquotas.register_limit_resolver(fn)\n"
                             "value = quotas._resolver\nimport testing_tools\n")
        self.assertEqual([t for t in _imported_targets(path, harmless) if TESTING_MODULE.match(t)], [])
        self.assertEqual(list(_resolver_writes(harmless)), [])

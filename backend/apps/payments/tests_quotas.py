"""Socle des quotas (ECA-03 Q1) : résolveur, interrupteur, `used` des membres, champs du récapitulatif, contrôles de
configuration, frontières. Les points d'application (offres, équipe, crédits) sont testés dans leurs propres tâches."""
import ast
import os
import re
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.core.checks import Tags
from django.core.checks import registry as checks_registry
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection
from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.identity import services as identity_services
from apps.identity.models import IdentitySettings, Membership, OrganizationInvitation, User
from apps.marketplace.models import MarketplaceSettings
from apps.moderation.models import AuditLog
from apps.platform_core import quotas

from . import plans_services
from .models import (
    Capability, Entitlement, EntitlementsSettings, Product, ProductVersion, ProductVersionCapability,
)
from .tests_plans import PlanBase

SUMMARY = '/api/v1/entitlements/summary/'
ORG = 'ORGANIZATION'
APPS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def switch_quotas(enabled):
    EntitlementsSettings.objects.update_or_create(
        pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': enabled})


def free_line(code):
    return ProductVersionCapability.objects.filter(version__product__code='FREE', capability__code=code)


def pro_line(code):
    return ProductVersionCapability.objects.filter(version__product__code='PLAN_PRO_DEMO', capability__code=code)


LOGGER = 'apps.payments.plans_services'


class ResolverTests(PlanBase):
    def setUp(self):
        super().setUp()
        # Chaque test repart d'un journal vierge : les erreurs de configuration ne sont journalisées qu'une fois.
        reported = mock.patch.object(plans_services, '_REPORTED_CONFIGURATION_ERRORS', set())
        reported.start()
        self.addCleanup(reported.stop)

    def test_resolver_is_registered_and_reads_the_free_baseline(self):
        resolved = quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING')
        self.assertEqual(resolved, quotas.Limit(limit=10, unlimited=False, provisional=True))

    def test_ensure_room_denies_at_the_limit_with_exact_body(self):
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10)
        self.assertEqual(raised.exception.extra['entitlement'], {
            'capability': 'CAP-PUB-LISTING', 'reason': 'limit_reached', 'limit': 10, 'used': 10,
            'upgrade_available': True})  # un plan vendable offre davantage
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=9)

    def test_has_room_gives_the_same_answer_without_figures(self):
        self.assertTrue(quotas.has_room(ORG, self.org.pk, 'CAP-TEAM-MEMBER', used=2))
        self.assertFalse(quotas.has_room(ORG, self.org.pk, 'CAP-TEAM-MEMBER', used=3))

    def test_paid_plan_raises_the_limit_at_once(self):
        self.pay_and_activate()
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10)
        with self.assertRaises(quotas.EntitlementDenied):
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=50)

    def test_switch_off_lets_everything_pass(self):
        switch_quotas(False)
        self.assertIsNone(quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING'))
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_enforcement_is_on_by_default(self):
        self.assertTrue(EntitlementsSettings.get_solo().enforce_quotas)

    def test_missing_limit_line_lets_it_pass_and_is_logged_once(self):
        ProductVersionCapability.objects.filter(capability__code='CAP-PUB-LISTING').delete()
        with self.assertLogs(LOGGER, level='ERROR') as logs:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)
        self.assertEqual(len(logs.output), 1)
        self.assertIn('CAP-PUB-LISTING', logs.output[0])
        self.assertIn('aucune ligne de limite', logs.output[0])
        with self.assertNoLogs(LOGGER, level='ERROR'):  # une fois par processus et par capacité
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)
        with self.assertLogs(LOGGER, level='ERROR'):  # une autre capacité a son propre signalement
            quotas.ensure_room(ORG, self.org.pk, 'CAP-INCONNUE', used=10_000)

    def test_unknown_capability_and_non_count_capability_pass(self):
        with self.assertLogs(LOGGER, level='ERROR'):
            quotas.ensure_room(ORG, self.org.pk, 'CAP-INCONNUE', used=10_000)
        with self.assertNoLogs(LOGGER, level='ERROR'):
            quotas.ensure_room(ORG, self.org.pk, 'CAP-ANALYTICS', used=10_000)  # niveau : rien à signaler

    def test_promotion_credits_never_go_through_the_gateway(self):
        # Mode FLOW (ECA-03 Q4) : `payments` applique lui-même le solde de crédits.
        self.assertIsNone(quotas.get_limit(ORG, self.org.pk, 'CAP-PROMO-CREDIT'))
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PROMO-CREDIT', used=10_000)

    def test_unlimited_plan_never_denies(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_no_upgrade_when_best_plan_is_already_held(self):
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')  # 50 membres : aucun plan vendable n'offre plus
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-TEAM-MEMBER', used=50)
        self.assertIs(raised.exception.extra['entitlement']['upgrade_available'], False)

    def test_team_capability_does_not_apply_to_personal_context(self):
        self.assertIsNone(quotas.get_limit('USER', self.owner.pk, 'CAP-TEAM-MEMBER'))
        quotas.ensure_room('USER', self.owner.pk, 'CAP-TEAM-MEMBER', used=10_000)

    def test_organization_plan_does_not_benefit_other_contexts(self):
        self.pay_and_activate()
        self.assertEqual(quotas.get_limit('USER', self.owner.pk, 'CAP-PUB-LISTING').limit, 10)

    def test_a_malformed_count_line_is_logged_once_and_fails_open(self):
        free_line('CAP-PUB-LISTING').update(limit_int=None, unlimited=False)
        with self.assertLogs(LOGGER, level='ERROR') as logs:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)
        self.assertIn('CAP-PUB-LISTING', logs.output[0])
        self.assertIn('FREE', logs.output[0])
        with self.assertNoLogs(LOGGER, level='ERROR'):
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_a_malformed_paid_line_never_brings_its_holder_back_to_the_free_baseline(self):
        self.pay_and_activate()
        pro_line('CAP-PUB-LISTING').update(limit_int=None, unlimited=False)
        with self.assertLogs(LOGGER, level='ERROR') as logs:
            resolved = quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING')
        self.assertEqual(resolved, quotas.Limit(limit=None, unlimited=False, provisional=True))  # et non 10 (socle)
        self.assertIn('PLAN_PRO_DEMO', logs.output[0])
        quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10_000)

    def test_a_malformed_baseline_line_does_not_hide_a_valid_paid_line(self):
        self.pay_and_activate()
        free_line('CAP-PUB-LISTING').update(limit_int=None, unlimited=False)
        with self.assertLogs(LOGGER, level='ERROR'):
            self.assertEqual(quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING').limit, 50)

    def test_the_baseline_is_the_first_free_product_in_back_office_order(self):
        # Plusieurs produits gratuits actifs (signalé par `payments.W001`) : même ordre que la liste des plans.
        other = Product.objects.create(code='AAA_FREE', is_free=True)  # même `sort_order` que FREE : le code départage
        version = ProductVersion.objects.create(
            product=other, version=1, status=ProductVersion.STATUS_PUBLISHED, name='Autre gratuit')
        ProductVersionCapability.objects.create(
            version=version, capability=Capability.objects.get(code='CAP-PUB-LISTING'), limit_int=3)
        self.assertEqual(quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING').limit, 3)
        Product.objects.filter(code='AAA_FREE').update(sort_order=9)
        self.assertEqual(quotas.get_limit(ORG, self.org.pk, 'CAP-PUB-LISTING').limit, 10)


class RankTests(SimpleTestCase):
    """Le rang d'une ligne se lit selon le TYPE de sa capacité (niveau ou nombre), jamais selon les champs remplis."""

    def rank(self, limit_type, **values):
        capability = Capability(code='CAP-X', label='X', limit_type=limit_type)
        return plans_services._rank((ProductVersionCapability(capability=capability, **values),))

    def test_count_lines_rank_by_number_even_with_a_stray_level(self):
        self.assertEqual(self.rank(Capability.LIMIT_COUNT, limit_int=5, level_code='ADVANCED'), (1, 5))
        self.assertEqual(self.rank(Capability.LIMIT_COUNT, limit_int=None), (1, 0))
        self.assertEqual(self.rank(Capability.LIMIT_COUNT, unlimited=True), (2, 0))

    def test_level_lines_rank_by_level(self):
        self.assertEqual(self.rank(Capability.LIMIT_LEVEL, level_code='STANDARD'), (1, 1))
        self.assertEqual(self.rank(Capability.LIMIT_LEVEL, level_code='', limit_int=99), (1, -1))


class ResolverCostTests(PlanBase):
    """Une opération qui passe ne lit ni le catalogue vendable ni l'occupation : 3 requêtes au plus."""

    def test_a_passing_ensure_room_costs_three_queries(self):
        self.pay_and_activate()
        EntitlementsSettings.get_solo()  # ligne déjà créée, comme en fonctionnement normal
        with CaptureQueriesContext(connection) as queries:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=0)
        self.assertEqual(len(queries), 3, [q['sql'] for q in queries])  # interrupteur, droits, lignes de limite

    @override_settings(CACHES={'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'quota-upgrade-ranks'}})
    def test_upgrade_is_computed_only_on_denial_and_cached(self):
        cache.clear()  # les tests tournent sur un cache factice : un vrai cache local pour ce test
        with mock.patch.object(plans_services, '_compute_upgrade_ranks',
                               wraps=plans_services._compute_upgrade_ranks) as compute:
            quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=0)
            self.assertFalse(quotas.has_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10))
            compute.assert_not_called()
            for _ in range(2):
                with self.assertRaises(quotas.EntitlementDenied):
                    quotas.ensure_room(ORG, self.org.pk, 'CAP-PUB-LISTING', used=10)
        self.assertEqual(compute.call_count, 1)  # le second refus lit le cache (60 s)

    def test_upgrade_ranks_cost_three_queries_whatever_the_catalog(self):
        with CaptureQueriesContext(connection) as queries:
            ranks = plans_services._compute_upgrade_ranks(ORG)
        self.assertEqual(len(queries), 3)  # versions, prix, lignes
        self.assertEqual(ranks['CAP-PUB-LISTING'], (2, 0))  # Premium : illimité
        self.assertEqual(ranks['CAP-TEAM-MEMBER'], (1, 50))


class CatalogValidationTests(PlanBase):
    def setUp(self):
        super().setUp()
        self.draft = ProductVersion.objects.create(
            product=Product.objects.get(code='PLAN_PRO_DEMO'), version=9, name='Brouillon')

    def line(self, code, **values):
        return ProductVersionCapability(version=self.draft, capability=Capability.objects.get(code=code), **values)

    def test_a_count_line_needs_a_limit_or_unlimited(self):
        with self.assertRaises(ValidationError) as raised:
            self.line('CAP-PUB-LISTING', limit_int=None, unlimited=False).full_clean()
        self.assertIn('limit_int', raised.exception.message_dict)

    def test_a_count_line_refuses_a_level(self):
        with self.assertRaises(ValidationError) as raised:
            self.line('CAP-PUB-LISTING', limit_int=5, level_code='ADVANCED').full_clean()
        self.assertIn('level_code', raised.exception.message_dict)

    def test_valid_lines_pass(self):
        self.line('CAP-PUB-LISTING', limit_int=0).full_clean()
        self.line('CAP-TEAM-MEMBER', unlimited=True).full_clean()
        self.line('CAP-ANALYTICS', level_code='BASIC').full_clean()  # niveau : pas de limite chiffrée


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

    def test_a_pending_invitation_is_not_counted(self):
        invited = User.objects.create_user(email='invited@example.com', password='x', full_name='Invitée')
        expires = timezone.now() + timedelta(days=1)
        OrganizationInvitation.objects.create(
            organization=self.org, role='EDITOR', token_hash='a' * 64, expires_at=expires, created_by=self.owner)
        OrganizationInvitation.objects.create(
            organization=self.org, role='ADMIN', token_hash='b' * 64, expires_at=expires, created_by=self.owner,
            status=OrganizationInvitation.STATUS_AWAITING_CONFIRMATION, accepted_by=invited)
        self.assertEqual(identity_services.count_active_members(self.org.pk), 1)  # le propriétaire seul
        self.assertEqual(self.caps(self.get())['CAP-TEAM-MEMBER']['used'], 1)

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
            self.assertIsInstance(item['upgrade_available'], bool)
        self.assertEqual(set(body), {'holder', 'scope', 'capabilities', 'current_entitlements'})

    def test_enforced_only_for_count_capabilities(self):
        caps = self.caps(self.get())
        for code in ('CAP-PUB-LISTING', 'CAP-TEAM-MEMBER', 'CAP-PROMO-CREDIT'):
            self.assertIs(caps[code]['enforced'], True, code)
        self.assertIs(caps['CAP-ANALYTICS']['enforced'], False)  # niveau de statistiques, jamais un quota

    def test_enforced_false_when_switched_off(self):
        switch_quotas(False)
        # Les crédits de promotion restent décomptés (ECA-03 Q4) : les couper offrirait des promotions gratuites.
        self.assertEqual(
            {c['code'] for c in self.get()['capabilities'] if c['enforced']}, {'CAP-PROMO-CREDIT'})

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

    def test_limited_scope_shows_no_plan_price_nor_expiry(self):
        editor = self.member('EDITOR')
        self.pay_and_activate()
        limited = self.get(editor)
        self.assertEqual(limited['scope'], 'limited')
        caps = self.caps(limited)
        self.assertIsNone(caps['CAP-PROMO-CREDIT']['resets_at'])  # échéance d'un droit : donnée de facturation
        self.assertIsInstance(caps['CAP-PUB-LISTING']['upgrade_available'], bool)
        self.assertNotIn('PLAN_PRO_DEMO', str(limited))
        self.assertNotIn('source', str(limited))
        self.assertNotIn('current_entitlements', limited)


class PlanChangesNoSettingTests(PlanBase):
    """Plan §11.10, ADR 0009 §6 : un plan ne relève aucune limite anti-abus ni aucun réglage d'un autre domaine."""

    def snapshot(self):
        identity_services.get_identity_settings()
        MarketplaceSettings.get_solo()
        return list(IdentitySettings.objects.values()), list(MarketplaceSettings.objects.values())

    def test_identity_and_marketplace_settings_are_the_same_with_and_without_a_plan(self):
        before = self.snapshot()
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        self.assertEqual(Entitlement.objects.get().status, Entitlement.ACTIVE)
        self.assertEqual(self.snapshot(), before)


class OrderAndBoundaryTests(PlanBase):
    def test_gateway_signature_receives_no_plan_or_price(self):
        import inspect
        for fn in (quotas.ensure_room, quotas.has_room):
            for name in inspect.signature(fn).parameters:
                for word in ('plan', 'price', 'entitlement', 'product'):
                    self.assertNotIn(word, name)


class DomainBoundaryTests(SimpleTestCase):
    """ADR 0012 (Conséquences) : `payments` -> `marketplace` / `identity` reste à sens unique, et la passerelle
    `platform_core` reste neutre. Ni import absolu, ni relatif, ni `import_module` / `__import__`, ni
    `get_model('payments', …)`, ni chemin `apps.payments…` en clair."""

    PAYMENTS = re.compile(r'^(apps\.)?payments(\.|$)')
    GATEWAY_FORBIDDEN = re.compile(r'^(apps\.)?(payments|marketplace|identity)(\.|$)')

    @staticmethod
    def sources(label):
        for root, dirs, files in os.walk(os.path.join(APPS_DIR, label)):
            dirs[:] = [d for d in dirs if d not in ('__pycache__', 'tests')]
            for name in files:
                if name.endswith('.py') and not name.startswith('tests'):
                    path = os.path.join(root, name)
                    with open(path, encoding='utf-8') as handle:
                        yield path, ast.parse(handle.read())

    @staticmethod
    def package_of(path):
        parts = os.path.relpath(os.path.dirname(path), APPS_DIR).replace(os.sep, '/').split('/')
        return '.'.join(['apps', *parts])

    def targets(self, path, tree):
        package = self.package_of(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                yield from (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ''
                if node.level:
                    base = package.split('.')[:len(package.split('.')) - (node.level - 1)]
                    module = '.'.join(base + ([node.module] if node.module else []))
                yield module
                yield from (f'{module}.{alias.name}' for alias in node.names)
            elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
                if name in ('import_module', '__import__', 'get_model') and isinstance(node.args[0].value, str):
                    yield node.args[0].value
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith('apps.'):
                yield node.value

    def test_marketplace_and_identity_never_import_payments(self):
        offenders = []
        for label in ('marketplace', 'identity'):
            for path, tree in self.sources(label):
                for target in self.targets(path, tree):
                    if self.PAYMENTS.match(target):
                        offenders.append(f'{os.path.relpath(path, APPS_DIR)}: {target}')
        self.assertEqual(offenders, [])

    def test_platform_core_imports_neither_payments_marketplace_nor_identity(self):
        offenders, scanned = [], 0
        for path, tree in self.sources('platform_core'):
            scanned += 1
            for target in self.targets(path, tree):
                if self.GATEWAY_FORBIDDEN.match(target):
                    offenders.append(f'{os.path.relpath(path, APPS_DIR)}: {target}')
        self.assertGreater(scanned, 5)  # quotas.py, services.py, etc. : le dossier a bien été lu
        self.assertEqual(offenders, [])

    def test_the_scanner_sees_every_import_form(self):
        fake = os.path.join(APPS_DIR, 'identity', 'management', 'commands', 'x.py')
        for line in (
            "import apps.payments.services",
            "from apps.payments import plans_services",
            "from ....payments import models",  # apps.identity.management.commands -> apps
            "from .... import payments",
            "importlib.import_module('apps.payments.services')",
            "__import__('apps.payments')",
            "apps.get_model('payments', 'Entitlement')",
            "TARGET = 'apps.payments.services'",
        ):
            with self.subTest(line=line):
                found = [t for t in self.targets(fake, ast.parse(line)) if self.PAYMENTS.match(t)]
                self.assertTrue(found, line)
        harmless = ast.parse("from ..marketplace import services\nimport payments_helper\n")
        self.assertEqual([t for t in self.targets(fake, harmless) if self.PAYMENTS.match(t)], [])


class SettingsAdminTests(PlanBase):
    def setUp(self):
        super().setUp()
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        from .admin import EntitlementsSettingsAdmin

        self.request = RequestFactory().post('/admin/')
        self.request.user = User.objects.create_superuser(email='quota-admin@example.com', password='x', full_name='A')
        self.admin = EntitlementsSettingsAdmin(EntitlementsSettings, site)

    def form(self, **data):
        from django.forms import modelform_factory

        form = modelform_factory(EntitlementsSettings, fields=['enforce_quotas'])(
            data=data, instance=EntitlementsSettings.objects.filter(pk=EntitlementsSettings.SINGLETON_ID).first())
        self.assertTrue(form.is_valid(), form.errors)
        return form

    def test_creation_is_audited_with_initial_values_and_lands_on_the_singleton(self):
        EntitlementsSettings.objects.all().delete()
        self.assertTrue(self.admin.has_add_permission(self.request))
        form = self.form()  # case décochée : quotas coupés dès la création
        self.admin.save_model(self.request, form.save(commit=False), form, change=False)
        self.assertEqual(list(EntitlementsSettings.objects.values_list('pk', flat=True)),
                         [EntitlementsSettings.SINGLETON_ID])
        self.assertFalse(plans_services.quotas_enforced())
        self.assertIn('enforce_quotas=False', AuditLog.objects.get(action='SETTINGS_CREATED').details)
        self.assertFalse(self.admin.has_add_permission(self.request))
        self.assertFalse(self.admin.has_delete_permission(self.request))

    def test_switching_quotas_is_audited(self):
        EntitlementsSettings.get_solo()
        form = self.form(enforce_quotas='')
        self.admin.save_model(self.request, form.save(commit=False), form, change=True)
        self.assertIn('enforce_quotas : True -> False', AuditLog.objects.get(action='SETTINGS_CHANGED').details)


class ProductVersionAdminTests(PlanBase):
    """Un brouillon reste soumis aux permissions Django du modèle : la règle « publiée = lecture seule » s'AJOUTE aux
    permissions, elle ne les remplace pas."""

    def setUp(self):
        super().setUp()
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        from .admin import ProductVersionAdmin

        self.admin = ProductVersionAdmin(ProductVersion, site)
        self.draft = ProductVersion.objects.create(
            product=Product.objects.get(code='PLAN_PRO_DEMO'), version=9, name='Brouillon')
        self.published = ProductVersion.objects.get(product__code='PLAN_PRO_DEMO', version=1)
        self.request = RequestFactory().get('/admin/')

    def staff(self, email, *codenames):
        from django.contrib.auth.models import Permission

        user = User.objects.create_user(email=email, password='x', full_name='Personnel', is_staff=True)
        user.user_permissions.set(Permission.objects.filter(content_type__app_label='payments', codename__in=codenames))
        self.request.user = User.objects.get(pk=user.pk)  # nouvelle instance : cache des permissions vide
        return self.request

    def test_a_draft_needs_the_change_and_delete_permissions(self):
        request = self.staff('lecture@example.com', 'view_productversion')
        self.assertFalse(self.admin.has_change_permission(request, self.draft))
        self.assertFalse(self.admin.has_delete_permission(request, self.draft))
        self.assertFalse(self.admin.has_change_permission(request))
        request = self.staff('catalogue@example.com', 'change_productversion', 'delete_productversion')
        self.assertTrue(self.admin.has_change_permission(request, self.draft))
        self.assertTrue(self.admin.has_delete_permission(request, self.draft))

    def test_a_published_version_stays_read_only_even_for_a_superuser(self):
        self.request.user = User.objects.create_superuser(email='su@example.com', password='x', full_name='S')
        self.assertTrue(self.admin.has_change_permission(self.request, self.draft))
        self.assertFalse(self.admin.has_change_permission(self.request, self.published))
        self.assertFalse(self.admin.has_delete_permission(self.request, self.published))
        self.assertFalse(self.admin.has_delete_permission(self.request))


class ConfigurationCheckTests(PlanBase):
    """`payments.W001` : configurations qui ouvrent un quota sans bruit (échec ouvert, ADR 0012 D1)."""

    def run_check(self, databases=('default',)):
        from .quota_checks import check_quota_configuration
        return check_quota_configuration(None, databases=list(databases) if databases else None)

    def test_seeded_catalog_is_complete(self):
        self.assertEqual(self.run_check(), [])

    def test_warns_when_a_baseline_line_is_missing(self):
        free_line('CAP-TEAM-MEMBER').delete()
        warnings = self.run_check()
        self.assertEqual([w.id for w in warnings], ['payments.W001'])
        self.assertIn('CAP-TEAM-MEMBER', warnings[0].msg)
        self.assertNotIn('CAP-PUB-LISTING', warnings[0].msg)

    def test_warns_when_a_baseline_capability_is_inactive(self):
        Capability.objects.filter(code='CAP-PUB-LISTING').update(is_active=False)
        self.assertIn('CAP-PUB-LISTING', self.run_check()[0].msg)

    def test_warns_without_a_published_free_product(self):
        Product.objects.filter(code='FREE').update(is_active=False)
        self.assertIn('aucun produit gratuit', self.run_check()[0].msg)

    def test_warns_on_an_applicable_count_line_without_limit_nor_unlimited(self):
        Product.objects.filter(code='PLAN_PRO_DEMO').update(is_demo=False)  # vendable en production : dans la portée
        pro_line('CAP-PUB-LISTING').update(limit_int=None)
        message = self.run_check()[0].msg
        self.assertIn('CAP-PUB-LISTING', message)
        self.assertIn('PLAN_PRO_DEMO', message)

    def test_warns_on_a_malformed_baseline_line(self):
        free_line('CAP-TEAM-MEMBER').update(limit_int=None)
        self.assertIn('CAP-TEAM-MEMBER sans limite', self.run_check()[0].msg)

    def test_ignores_malformed_lines_out_of_the_scope_of_w002(self):
        pro_line('CAP-PUB-LISTING').update(limit_int=None)  # plan de démonstration : jamais vendu en production
        self.assertEqual(self.run_check(), [])
        pro_line('CAP-PUB-LISTING').update(limit_int=50)
        Product.objects.filter(code='PLAN_PRO_DEMO').update(is_demo=False)
        draft = ProductVersion.objects.create(product=Product.objects.get(code='PLAN_PRO_DEMO'), version=9, name='B')
        ProductVersionCapability.objects.create(
            version=draft, capability=Capability.objects.get(code='CAP-PUB-LISTING'), limit_int=None)
        self.assertEqual(self.run_check(), [])  # brouillon : ne s'applique à personne

    def test_warns_with_several_free_products_and_names_the_baseline(self):
        other = Product.objects.create(code='ZZ_FREE', is_free=True, sort_order=5)
        ProductVersion.objects.create(
            product=other, version=1, status=ProductVersion.STATUS_PUBLISHED, name='Autre gratuit')
        warnings = self.run_check()
        self.assertEqual([w.id for w in warnings], ['payments.W001'])
        self.assertIn('plusieurs produits gratuits actifs (FREE, ZZ_FREE)', warnings[0].msg)
        self.assertIn('seul FREE sert de socle', warnings[0].msg)

    def test_silent_when_quotas_are_switched_off_or_without_database(self):
        free_line('CAP-TEAM-MEMBER').delete()
        self.assertEqual(len(self.run_check(databases=None)), 0)  # contrôle de base non demandé
        switch_quotas(False)
        self.assertEqual(self.run_check(), [])

    def test_silent_when_the_database_is_not_ready(self):
        with mock.patch.object(plans_services, 'quota_configuration_problems', side_effect=OperationalError):
            self.assertEqual(self.run_check(), [])


class ProductionCheckTests(PlanBase):
    """`payments.W002` : quotas appliqués encore provisoires, en production."""

    def run_check(self):
        from .quota_checks import check_provisional_quotas
        return check_provisional_quotas(None, databases=['default'])

    def in_production(self):
        return mock.patch('apps.payments.conf.environment', return_value='production')

    def test_silent_outside_production(self):
        self.assertEqual(self.run_check(), [])

    def test_warns_in_production_while_a_limit_is_provisional(self):
        with self.in_production():
            warnings = self.run_check()
        self.assertEqual([w.id for w in warnings], ['payments.W002'])
        self.assertIn('CAP-PUB-LISTING', warnings[0].msg)
        # Une version publiée ne se modifie pas : le conseil ne propose jamais de décocher « provisoire » sur place.
        self.assertIn('publier une nouvelle version définitive', warnings[0].hint)
        self.assertIn('y migrer les droits', warnings[0].hint)

    def test_the_free_baseline_counts_even_if_marked_demo(self):
        # Le socle gratuit semé est `is_demo` mais s'applique à tous : ses valeurs provisoires sont signalées.
        ProductVersionCapability.objects.exclude(version__product__code='FREE').update(is_provisional=False)
        self.assertTrue(Product.objects.get(code='FREE').is_demo)
        with self.in_production():
            self.assertEqual([w.id for w in self.run_check()], ['payments.W002'])

    def test_demo_paid_plans_are_excluded(self):
        free_line('CAP-PUB-LISTING').update(is_provisional=False)
        free_line('CAP-TEAM-MEMBER').update(is_provisional=False)
        free_line('CAP-PROMO-CREDIT').update(is_provisional=False)
        with self.in_production():  # Pro et Premium (démonstration) restent provisoires : jamais vendus en production
            self.assertEqual(self.run_check(), [])
            Product.objects.filter(code='PLAN_PRO_DEMO').update(is_demo=False)
            self.assertIn('CAP-PUB-LISTING', self.run_check()[0].msg)

    def test_a_retired_version_held_by_an_active_entitlement_counts(self):
        self.pay_and_activate()
        ProductVersionCapability.objects.filter(version__product__code='FREE').update(is_provisional=False)
        Product.objects.filter(code='PLAN_PRO_DEMO').update(is_demo=False, is_active=False)
        ProductVersion.objects.filter(product__code='PLAN_PRO_DEMO').update(status=ProductVersion.STATUS_RETIRED)
        with self.in_production():
            self.assertIn('CAP-TEAM-MEMBER', self.run_check()[0].msg)
            Entitlement.objects.update(status=Entitlement.EXPIRED)
            self.assertEqual(self.run_check(), [])

    def test_silent_in_production_once_validated_or_switched_off(self):
        with self.in_production():
            switch_quotas(False)
            self.assertEqual(self.run_check(), [])
            EntitlementsSettings.objects.update(enforce_quotas=True)
            ProductVersionCapability.objects.update(is_provisional=False)
            self.assertEqual(self.run_check(), [])

    def test_reads_the_switch_without_creating_its_row(self):
        EntitlementsSettings.objects.all().delete()
        with self.in_production():
            self.assertEqual([w.id for w in self.run_check()], ['payments.W002'])  # absente : vrai par défaut
        self.assertFalse(EntitlementsSettings.objects.exists())

    def test_silent_when_the_database_is_not_ready(self):
        with self.in_production(), mock.patch.object(
                plans_services, 'provisional_enforced_limits', side_effect=OperationalError("no such table")):
            self.assertEqual(self.run_check(), [])

    def test_checks_are_registered_as_database_checks(self):
        by_name = {c.__name__: c for c in checks_registry.registry.registered_checks}
        for name in ('check_quota_configuration', 'check_provisional_quotas'):
            self.assertIn(Tags.database, by_name[name].tags)

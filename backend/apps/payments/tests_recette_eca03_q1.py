"""Recette ECA-03 Q1 (qa-testeur) : noyau d'application des quotas des plans.

Critères vérifiés (plan ECA-03 §11, tests 1, 7, 10, 12, limités au périmètre Q1) : passerelle `platform_core.quotas`
(échec ouvert, corps d'erreur, `upgrade_available`, types), ordre permission puis quota, frontières entre domaines,
champs `resets_at` / `enforced` du récapitulatif, contrôles Django `payments.W001` / `payments.W002`, réglages à ligne
unique (orphelines au back-office, `repair_singleton_settings`), journal des erreurs de configuration.

Ces tests complètent ceux du développeur (`platform_core/tests_quotas.py`, `payments/tests_quotas.py`,
`common/tests_singleton.py`) sans les dupliquer : ils passent par le registre des contrôles, l'URL réelle du
back-office et l'ensemble des 18 modèles de réglages. Les deux anomalies du rapport de recette (crochet `upgrade`
remplaçable, `used` négatif accepté) sont corrigées par ECA-03-S : leurs tests passent sans `expectedFailure`.
"""
import dataclasses
import inspect
import io
import json
import re
import uuid
from datetime import timedelta
from unittest import mock

from django.apps import apps as django_apps
from django.contrib import admin as django_admin
from django.core.checks import WARNING, Tags, run_checks
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from apps.common.admin_mixins import SingletonSettingsAdminMixin
from apps.common.contexts import DENY_CODES, DENY_PERMISSION, DENY_RELATION, ContextDenied
from apps.common.singletons import singleton_models
from apps.identity import services as identity_services
from apps.identity.models import IdentitySettings, Organization, User
from apps.moderation.models import AuditLog
from apps.platform_core import quotas
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import quota_resolver

from . import plans_services
from .models import Entitlement, EntitlementsSettings, Product, ProductVersion, ProductVersionCapability
from .tests_plans import PlanBase

ORG = 'ORGANIZATION'
CAP_PUB = 'CAP-PUB-LISTING'
CAP_TEAM = 'CAP-TEAM-MEMBER'
SUMMARY = '/api/v1/entitlements/summary/'
LOGGER = 'apps.payments.plans_services'
HOLDER = (ORG, uuid.UUID(int=42))
SETTINGS_MODELS_COUNT = 18  # modèles de réglages à ligne unique au 25/12/2026 (brief ECA-03-Q1-T)


def _render(exc):
    """Corps JSON rendu par le gestionnaire d'erreurs du projet (même chemin qu'une vraie vue DRF)."""
    class Boom(APIView):
        authentication_classes = []
        permission_classes = []

        def get(self, request):
            raise exc

    response = Boom.as_view()(APIRequestFactory().get('/recette'))
    return response.status_code, json.loads(json.dumps(response.data))


def _make_orphan(model, **values):
    """Ligne orpheline écrite comme avant ECA-03 Q1 (clé aléatoire, sans `save`)."""
    row = model(id=uuid.uuid4(), **values)
    model.objects.bulk_create([row])
    return model.objects.get(pk=row.pk)


def _settings_snapshot():
    return {model._meta.label: list(model.objects.order_by('pk').values()) for model in singleton_models()}


# --- Critère 1 : passerelle, avec un résolveur de substitution ------------------------------------------------------

class RecetteECA03Q1PasserelleTests(SimpleTestCase):
    def setUp(self):
        swap = quota_resolver(None)
        swap.__enter__()
        self.addCleanup(swap.__exit__, None, None, None)

    def use(self, limit, upgrade=None):
        quotas._resolver, quotas._upgrade_resolver = (lambda *a: limit), upgrade

    def test_eca03_q1_c1_sous_a_et_au_dela_de_la_limite(self):
        self.use(quotas.Limit(limit=3))
        for used in (0, 1, 2):
            quotas.ensure_room(*HOLDER, CAP_PUB, used=used)
            self.assertTrue(quotas.has_room(*HOLDER, CAP_PUB, used=used))
        for used, adding in ((3, 1), (4, 1), (2, 2), (0, 4)):
            with self.subTest(used=used, adding=adding):
                with self.assertRaises(quotas.EntitlementDenied) as raised:
                    quotas.ensure_room(*HOLDER, CAP_PUB, used=used, adding=adding)
                # `used` du corps = occupation fournie par l'appelant (jamais `used + adding`).
                self.assertEqual(raised.exception.extra['entitlement']['used'], used)
                self.assertFalse(quotas.has_room(*HOLDER, CAP_PUB, used=used, adding=adding))

    def test_eca03_q1_c1_limite_zero_refuse_la_premiere_unite(self):
        self.use(quotas.Limit(limit=0))
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(*HOLDER, CAP_PUB, used=0)
        self.assertEqual(raised.exception.extra['entitlement']['limit'], 0)

    def test_eca03_q1_c1_illimite_l_emporte_sur_un_chiffre(self):
        # `unlimited` prime même si une limite chiffrée accompagne la ligne : jamais d'erreur.
        self.use(quotas.Limit(limit=5, unlimited=True))
        quotas.ensure_room(*HOLDER, CAP_PUB, used=10_000, adding=10_000)
        self.assertTrue(quotas.has_room(*HOLDER, CAP_PUB, used=10_000))

    def test_eca03_q1_c1_types_controles_meme_sans_resolveur(self):
        # Une erreur de l'appelant se voit même quand la passerelle laisse tout passer (échec ouvert).
        for kwargs in ({'used': '1'}, {'used': 1.0}, {'used': None}, {'used': False},
                       {'used': 1, 'adding': True}, {'used': 1, 'adding': '1'}, {'used': 1, 'adding': None}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(TypeError):
                    quotas.ensure_room(*HOLDER, CAP_PUB, **kwargs)
                with self.assertRaises(TypeError):
                    quotas.has_room(*HOLDER, CAP_PUB, **kwargs)

    def test_eca03_q1_c1_used_et_adding_sont_nommes(self):
        for fn in (quotas.ensure_room, quotas.has_room):
            params = inspect.signature(fn).parameters
            self.assertEqual(list(params), ['holder_type', 'holder_id', 'capability', 'used', 'adding'])
            self.assertEqual(params['used'].kind, inspect.Parameter.KEYWORD_ONLY)
            self.assertEqual(params['adding'].kind, inspect.Parameter.KEYWORD_ONLY)
        with self.assertRaises(TypeError):
            quotas.ensure_room(*HOLDER, CAP_PUB, 3)  # `used` positionnel refusé

    def test_eca03_q1_c1_corps_exact_et_neutre_pour_toutes_les_limites(self):
        for limit in (0, 1, 7, 10, 50, 1000):
            with self.subTest(limit=limit):
                status, body = _render(quotas.EntitlementDenied(CAP_TEAM, limit=limit, used=limit))
                self.assertEqual(status, 403)
                self.assertEqual(body, {
                    'detail': "La limite incluse dans votre formule est atteinte pour cette action.",
                    'code': 'DENY_ENTITLEMENT',
                    'entitlement': {'capability': CAP_TEAM, 'reason': 'limit_reached', 'limit': limit,
                                    'used': limit, 'upgrade_available': False},
                })
                self.assertIsNone(re.search(r'\d', body['detail']))
                for word in ('PLAN', 'Pro', 'Premium', 'FREE', 'USD', 'CDF', '$', 'prix', '@'):
                    self.assertNotIn(word, body['detail'])

    def test_eca03_q1_c1_upgrade_available_toujours_booleen(self):
        for hook_value, expected in ((1, True), ('oui', True), (0, False), (None, False), ([], False)):
            with self.subTest(hook_value=hook_value):
                self.use(quotas.Limit(limit=1), upgrade=lambda *a, v=hook_value: v)
                with self.assertRaises(quotas.EntitlementDenied) as raised:
                    quotas.ensure_room(*HOLDER, CAP_PUB, used=1)
                self.assertIs(raised.exception.extra['entitlement']['upgrade_available'], expected)

    def test_eca03_q1_c1_ni_le_passage_ni_adding_nul_ne_consultent_le_crochet(self):
        calls = []
        self.use(quotas.Limit(limit=1), upgrade=lambda *a: calls.append(a) or True)
        quotas.ensure_room(*HOLDER, CAP_PUB, used=0)
        quotas.ensure_room(*HOLDER, CAP_PUB, used=50, adding=0)
        self.assertFalse(quotas.has_room(*HOLDER, CAP_PUB, used=50))
        self.assertEqual(calls, [])

    def test_eca03_q1_c10_limit_ne_porte_ni_prix_ni_plan(self):
        self.assertEqual([f.name for f in dataclasses.fields(quotas.Limit)], ['limit', 'unlimited', 'provisional'])
        params = inspect.signature(quotas.EntitlementDenied.__init__).parameters
        self.assertEqual(list(params), ['self', 'capability', 'limit', 'used', 'upgrade_available'])

    def test_eca03_q1_anomalie_resolveur_unique_le_crochet_upgrade_est_remplacable(self):
        """ANOMALIE (mineure, corrigée par ECA-03-S, A2) : `register_limit_resolver` refusait un autre résolveur mais
        remplaçait sans bruit le crochet `upgrade` quand on réenregistrait la même fonction ; sans `upgrade`, il
        retirait même le crochet (upgrade_available toujours faux)."""
        def resolver(*a):
            return quotas.Limit(limit=1)

        def first_hook(*a):
            return True

        quotas.register_limit_resolver(resolver, upgrade=first_hook)
        with self.assertRaises(RuntimeError):
            quotas.register_limit_resolver(resolver, upgrade=None)

    def test_eca03_q1_anomalie_used_negatif_accepte(self):
        """ANOMALIE (mineure, corrigée par ECA-03-S, A1) : `used` négatif (erreur de l'appelant, comme un type faux)
        passait le contrôle et ouvrait le quota : limite 0, `used=-1`, `adding=1` -> aucune erreur."""
        self.use(quotas.Limit(limit=0))
        with self.assertRaises((TypeError, ValueError)):
            quotas.ensure_room(*HOLDER, CAP_PUB, used=-1, adding=1)


# --- Critère 1 avec le vrai résolveur de `payments` -----------------------------------------------------------------

class RecetteECA03Q1ResolveurTests(PlanBase):
    def setUp(self):
        super().setUp()
        reported = mock.patch.object(plans_services, '_REPORTED_CONFIGURATION_ERRORS', set())
        reported.start()
        self.addCleanup(reported.stop)

    def test_eca03_q1_c1_socle_gratuit_sous_a_et_au_dela(self):
        quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=9)
        quotas.ensure_room(ORG, self.org.pk, CAP_TEAM, used=2)
        for capability, limit in ((CAP_PUB, 10), (CAP_TEAM, 3)):
            with self.subTest(capability=capability):
                with self.assertRaises(quotas.EntitlementDenied) as raised:
                    quotas.ensure_room(ORG, self.org.pk, capability, used=limit)
                status, body = _render(raised.exception)
                self.assertEqual(status, 403)
                self.assertEqual(body['entitlement'], {
                    'capability': capability, 'reason': 'limit_reached', 'limit': limit, 'used': limit,
                    'upgrade_available': True})
                self.assertNotIn(str(self.org.pk), json.dumps(body))
                self.assertNotIn('PLAN_', json.dumps(body))

    def test_eca03_q1_c1_interrupteur_coupe_puis_retabli(self):
        EntitlementsSettings.objects.update_or_create(
            pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False})
        quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10_000)
        quotas.ensure_room(ORG, self.org.pk, CAP_TEAM, used=10_000)
        EntitlementsSettings.objects.filter(pk=EntitlementsSettings.SINGLETON_ID).update(enforce_quotas=True)
        with self.assertRaises(quotas.EntitlementDenied):  # aucune mise en cache de l'interrupteur
            quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10)

    def test_eca03_q1_c1_sans_resolveur_et_sans_ligne(self):
        with quota_resolver(None):
            quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10_000)
        ProductVersionCapability.objects.filter(capability__code=CAP_TEAM).delete()  # aucune ligne, aucun plan
        with self.assertLogs(LOGGER, level='ERROR'):
            quotas.ensure_room(ORG, self.org.pk, CAP_TEAM, used=10_000)

    def test_eca03_q1_c1_upgrade_faux_en_production_plans_de_demonstration_non_vendables(self):
        with override_settings(DJANGO_ENV='production'):
            with self.assertRaises(quotas.EntitlementDenied) as raised:
                quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10)
        self.assertIs(raised.exception.extra['entitlement']['upgrade_available'], False)

    def test_eca03_q1_c1_plan_expire_retombe_sur_le_socle_sans_rien_supprimer(self):
        self.pay_and_activate()
        quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=49)
        plans_services.expire_entitlements(now=timezone.now() + timedelta(days=400))
        self.assertEqual(Entitlement.objects.get().status, Entitlement.EXPIRED)
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10)
        self.assertEqual(raised.exception.extra['entitlement']['limit'], 10)

    def test_eca03_q1_journal_de_configuration_une_fois_par_cas_et_capacite_sans_donnee_personnelle(self):
        other = Organization.objects.create(name='Deuxième atelier', org_type='ENTREPRISE')
        holders = ((ORG, self.org.pk), (ORG, other.pk), ('USER', self.owner.pk))
        ProductVersionCapability.objects.filter(
            version__product__code='FREE', capability__code=CAP_PUB).update(limit_int=None, unlimited=False)
        with self.assertLogs(LOGGER, level='ERROR') as malformed:
            for holder in holders:
                quotas.ensure_room(*holder, CAP_PUB, used=10_000)
                quotas.has_room(*holder, CAP_PUB, used=10_000)
        self.assertEqual(len(malformed.records), 1)  # 6 appels, 3 titulaires : une seule trace
        ProductVersionCapability.objects.filter(capability__code=CAP_PUB).delete()
        with self.assertLogs(LOGGER, level='ERROR') as missing:  # autre cas, même capacité : sa propre trace
            for holder in holders:
                quotas.ensure_room(*holder, CAP_PUB, used=10_000)
        self.assertEqual(len(missing.records), 1)
        for record in malformed.records + missing.records:
            message = record.getMessage()
            for personal in (str(self.org.pk), str(other.pk), str(self.owner.pk), self.owner.email,
                             self.org.name, other.name):
                self.assertNotIn(personal, message)

    def test_eca03_q1_un_refus_de_la_passerelle_n_ecrit_aucun_journal_d_audit(self):
        # `ENTITLEMENT_LIMIT_REACHED` est écrit par les points d'application (Q2, Q3), hors transaction annulée :
        # jamais par la passerelle elle-même (plan ECA-03 §7 et §13).
        before = AuditLog.objects.count()
        with self.assertRaises(quotas.EntitlementDenied):
            quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10)
        self.assertFalse(quotas.has_room(ORG, self.org.pk, CAP_PUB, used=10))
        self.assertEqual(AuditLog.objects.count(), before)
        self.assertFalse(AuditLog.objects.filter(action='ENTITLEMENT_LIMIT_REACHED').exists())


# --- Critère 7 : la permission prime sur le quota -------------------------------------------------------------------

class RecetteECA03Q1OrdreTests(PlanBase):
    """À ce stade, aucun point d'entrée n'appelle la passerelle (Q2–Q4). On vérifie le contrat sur un appelant type :
    autorisation par objet (`authorize_on`) puis `ensure_room`, et l'indépendance de la passerelle envers l'acteur."""

    def appelant_type(self, user, used):
        identity_services.authorize_on(user, ORG, self.org.pk, 'offer.publish')
        quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=used)

    def code_of(self, callable_):
        try:
            callable_()
        except (ContextDenied, quotas.EntitlementDenied) as exc:
            return _render(exc)[1]['code']
        return None

    def test_eca03_q1_c7_sans_permission_le_refus_de_permission_prime(self):
        analyst = self.member('ANALYST')
        stranger = User.objects.create_user(email='tiers@example.com', password='x', full_name='Tiers')
        self.assertEqual(self.code_of(lambda: self.appelant_type(self.owner, used=10)), 'DENY_ENTITLEMENT')
        self.assertEqual(self.code_of(lambda: self.appelant_type(analyst, used=10)), DENY_PERMISSION)
        self.assertEqual(self.code_of(lambda: self.appelant_type(stranger, used=10)), DENY_RELATION)

    def test_eca03_q1_c7_regle_2_un_plan_n_ouvre_aucune_permission(self):
        analyst = self.member('ANALYST')
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')  # offres illimitées
        self.assertIsNone(self.code_of(lambda: self.appelant_type(self.owner, used=10_000)))
        self.assertEqual(self.code_of(lambda: self.appelant_type(analyst, used=0)), DENY_PERMISSION)

    def test_eca03_q1_c7_le_refus_de_quota_n_est_pas_un_refus_de_permission(self):
        denied = quotas.EntitlementDenied(CAP_PUB, limit=1, used=1)
        self.assertNotIsInstance(denied, ContextDenied)
        self.assertNotIsInstance(denied, DRFPermissionDenied)
        self.assertNotIn('DENY_ENTITLEMENT', DENY_CODES)
        status, body = _render(ContextDenied(DENY_PERMISSION))
        self.assertEqual((status, set(body)), (403, {'detail', 'code'}))  # un refus de permission sans bloc quota

    def test_eca03_q1_c7_passerelle_et_resolveur_ignorent_l_acteur(self):
        self.assertEqual(list(inspect.signature(plans_services._resolve_limit).parameters),
                         ['holder_type', 'holder_id', 'capability'])
        forbidden = AssertionError("la passerelle ne doit jamais autoriser")
        with mock.patch('apps.identity.acting.authorize_on', side_effect=forbidden), \
                mock.patch('apps.identity.acting.authorize', side_effect=forbidden), \
                mock.patch('apps.identity.acting.can', side_effect=forbidden), \
                mock.patch.object(identity_services, 'authorize_on', side_effect=forbidden), \
                mock.patch.object(identity_services, 'authorize', side_effect=forbidden), \
                mock.patch.object(identity_services, 'can', side_effect=forbidden):
            quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=0)
            self.assertFalse(quotas.has_room(ORG, self.org.pk, CAP_TEAM, used=3))
            with self.assertRaises(quotas.EntitlementDenied):
                quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10)


# --- Critère 10 : frontières --------------------------------------------------------------------------------------

class RecetteECA03Q1FrontieresTests(PlanBase):
    def test_eca03_q1_c10_aucune_migration_ni_relation_de_marketplace_ou_identity_vers_payments(self):
        loader = MigrationLoader(None, ignore_no_migrations=True)
        offenders = [
            f'{app}.{name} -> {dep}'
            for (app, name), migration in loader.disk_migrations.items() if app in ('marketplace', 'identity')
            for dep in list(migration.dependencies) + list(getattr(migration, 'run_before', []))
            if dep[0] == 'payments'
        ]
        for label in ('marketplace', 'identity'):
            for model in django_apps.get_app_config(label).get_models():
                for field in model._meta.get_fields():
                    if field.is_relation and not field.auto_created and field.related_model is not None \
                            and field.related_model._meta.app_label == 'payments':
                        offenders.append(f'{model._meta.label}.{field.name}')
        self.assertEqual(offenders, [])

    def test_eca03_q1_c10_aucun_reglage_ne_change_avec_un_plan_achete_puis_expire(self):
        for model in singleton_models():
            model.get_solo()
        before = _settings_snapshot()
        self.assertEqual(len(before), SETTINGS_MODELS_COUNT)
        self.pay_and_activate(product='PLAN_PREMIUM_DEMO')
        self.client_for(self.owner).get(SUMMARY, **self.org_headers())
        quotas.ensure_room(ORG, self.org.pk, CAP_PUB, used=10_000)
        self.assertEqual(_settings_snapshot(), before)
        plans_services.expire_entitlements(now=timezone.now() + timedelta(days=400))
        self.assertEqual(_settings_snapshot(), before)
        # Limites anti-abus lues par `identity` : identiques (ADR 0009 §6).
        settings = identity_services.get_identity_settings()
        self.assertEqual(
            (settings.max_pending_invitations, settings.max_categories_per_context),
            (before['identity.IdentitySettings'][0]['max_pending_invitations'],
             before['identity.IdentitySettings'][0]['max_categories_per_context']))


# --- Récapitulatif : `resets_at` et `enforced` --------------------------------------------------------------------

class RecetteECA03Q1RecapitulatifTests(PlanBase):
    def get(self, user):
        response = self.client_for(user).get(SUMMARY, **self.org_headers())
        self.assertEqual(response.status_code, 200, response.content)
        return response.json(), response.content.decode()

    def test_eca03_q1_resets_at_nul_dans_la_vue_limitee_pour_chaque_role_sans_facturation(self):
        roles = {role: self.member(role) for role in ('ADMIN', 'EDITOR', 'ANALYST', 'MEMBER')}
        self.pay_and_activate()
        expiries = set()
        for user in (self.owner, roles['ADMIN']):  # facturation visible : l'échéance du droit des crédits
            body, _raw = self.get(user)
            self.assertEqual(body['scope'], 'full')
            credits = {c['code']: c for c in body['capabilities']}['CAP-PROMO-CREDIT']
            self.assertEqual(credits['resets_at'], body['current_entitlements'][0]['expires_at'])
            self.assertIsNotNone(credits['resets_at'])
            expiries.add(credits['resets_at'])
        self.assertEqual(len(expiries), 1)
        stamp = expiries.pop()[:16]  # « AAAA-MM-JJTHH:MM », quel que soit le format du fuseau
        for role in ('EDITOR', 'ANALYST', 'MEMBER'):
            with self.subTest(role=role):
                body, raw = self.get(roles[role])
                self.assertEqual(body['scope'], 'limited')
                self.assertTrue(all(c['resets_at'] is None for c in body['capabilities']))
                self.assertNotIn(stamp, raw)  # l'échéance du droit n'apparaît nulle part
                self.assertNotIn('current_entitlements', body)
                self.assertNotIn('PLAN_PRO_DEMO', raw)

    def test_eca03_q1_enforced_suit_l_interrupteur_bascule_au_back_office(self):
        body, _raw = self.get(self.owner)
        enforced = {c['code']: c['enforced'] for c in body['capabilities']}
        self.assertEqual(enforced, {CAP_PUB: True, CAP_TEAM: True, 'CAP-PROMO-CREDIT': True, 'CAP-ANALYTICS': False})
        superuser = User.objects.create_superuser(email='recette-admin@example.com', password='x', full_name='A')
        self.client.force_login(superuser)
        EntitlementsSettings.get_solo()
        url = reverse('admin:payments_entitlementssettings_change', args=[EntitlementsSettings.SINGLETON_ID])
        response = self.client.post(url, {})  # case décochée
        self.assertEqual(response.status_code, 302)
        self.assertIn('enforce_quotas : True -> False', AuditLog.objects.get(action='SETTINGS_CHANGED').details)
        body, _raw = self.get(self.owner)
        # Seuls les crédits de promotion restent décomptés, interrupteur coupé (ECA-03 Q4).
        self.assertEqual({c['code'] for c in body['capabilities'] if c['enforced']}, {'CAP-PROMO-CREDIT'})
        self.assertTrue(quotas.has_room(ORG, self.org.pk, CAP_PUB, used=10_000))  # effet immédiat sur la passerelle
        self.client.post(url, {'enforce_quotas': 'on'})
        body, _raw = self.get(self.owner)
        self.assertIs({c['code']: c for c in body['capabilities']}[CAP_PUB]['enforced'], True)
        self.assertFalse(quotas.has_room(ORG, self.org.pk, CAP_PUB, used=10))


# --- Contrôles Django, par le registre réel ----------------------------------------------------------------------

class RecetteECA03Q1ControlesTests(PlanBase):
    def ids(self, **kwargs):
        return [(m.id, m.level) for m in run_checks(tags=[Tags.database], **kwargs)
                if m.id in ('payments.W001', 'payments.W002')]

    def test_eca03_q1_w002_en_production_tant_qu_une_limite_est_provisoire(self):
        self.assertEqual(self.ids(databases=['default']), [])  # hors production : silencieux
        with override_settings(DJANGO_ENV='production'):
            self.assertEqual(self.ids(), [])  # contrôle de base non demandé : rien
            messages = [m for m in run_checks(tags=[Tags.database], databases=['default'])
                        if m.id == 'payments.W002']
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0].level, WARNING)  # jamais bloquant
            for code in (CAP_PUB, CAP_TEAM):
                self.assertIn(code, messages[0].msg)
            ProductVersionCapability.objects.update(is_provisional=False)  # valeurs validées par le client
            self.assertEqual(self.ids(databases=['default']), [])

    def test_eca03_q1_w001_plusieurs_produits_gratuits_actifs(self):
        self.assertEqual(self.ids(databases=['default']), [])
        other = Product.objects.create(code='FREE_BIS', is_free=True, sort_order=50)
        ProductVersion.objects.create(product=other, version=1, status=ProductVersion.STATUS_PUBLISHED, name='Bis')
        self.assertEqual(self.ids(databases=['default']), [('payments.W001', WARNING)])
        other.is_active = False
        other.save()
        self.assertEqual(self.ids(databases=['default']), [])


# --- Réglages à ligne unique : les 18 modèles -------------------------------------------------------------------

class RecetteECA03Q1ReglagesTests(PlanBase):
    def setUp(self):
        super().setUp()
        self.superuser = User.objects.create_superuser(email='recette-su@example.com', password='x', full_name='S')

    def test_eca03_q1_les_18_reglages_passent_par_le_mixin(self):
        models = singleton_models()
        self.assertEqual(len(models), SETTINGS_MODELS_COUNT, [m._meta.label for m in models])
        for model in models:
            with self.subTest(model=model._meta.label):
                model_admin = django_admin.site._registry.get(model)
                self.assertIsNotNone(model_admin, "réglage absent du back-office")
                self.assertIsInstance(model_admin, SingletonSettingsAdminMixin)

    def test_eca03_q1_orpheline_lecture_seule_et_post_403_sans_ecriture_ni_journal(self):
        self.client.force_login(self.superuser)
        for model in singleton_models():
            label = model._meta.label
            with self.subTest(model=label):
                model.get_solo()
                orphan = _make_orphan(model)
                url = reverse(f'admin:{model._meta.app_label}_{model._meta.model_name}_change', args=[orphan.pk])
                before, audits, events = _settings_snapshot()[label], AuditLog.objects.count(), \
                    OutboxEvent.objects.count()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, 'name="_save"')
                response = self.client.post(url, {'_save': 'Enregistrer'})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(_settings_snapshot()[label], before)
                self.assertEqual(AuditLog.objects.count(), audits)
                self.assertEqual(OutboxEvent.objects.count(), events)
                delete_url = reverse(
                    f'admin:{model._meta.app_label}_{model._meta.model_name}_delete', args=[orphan.pk])
                self.assertEqual(self.client.post(delete_url, {'post': 'yes'}).status_code, 403)
                self.assertTrue(model.objects.filter(pk=orphan.pk).exists())

    def run_command(self, *args):
        out = io.StringIO()
        call_command('repair_singleton_settings', *args, stdout=out)
        return out.getvalue()

    def test_eca03_q1_dry_run_n_ecrit_rien_sur_les_18_reglages_puis_la_passe_repare(self):
        models = singleton_models()
        for index, model in enumerate(models):
            model.objects.all().delete()
            if index % 2:
                model.get_solo()  # ligne unique présente : conflit, jamais écrasé
            _make_orphan(model)
        before, audits, events = _settings_snapshot(), AuditLog.objects.count(), OutboxEvent.objects.count()
        output = self.run_command('--dry-run')
        self.assertEqual(_settings_snapshot(), before)
        self.assertEqual((AuditLog.objects.count(), OutboxEvent.objects.count()), (audits, events))
        self.assertIn('9 réglage(s) à réparer (simulation', output)
        with self.assertRaises(CommandError):  # ECA-03-S : toute écriture exige un acteur
            self.run_command()
        self.assertEqual(_settings_snapshot(), before)
        self.run_command('--actor', self.superuser.email)
        repaired = AuditLog.objects.filter(action='SETTINGS_SINGLETON_REPAIRED')
        self.assertEqual(repaired.count(), 9)
        self.assertTrue(all(entry.actor_id == self.superuser.pk for entry in repaired))
        for index, model in enumerate(models):
            with self.subTest(model=model._meta.label):
                pks = set(model.objects.values_list('pk', flat=True))
                if index % 2:
                    self.assertEqual(len(pks), 2)  # conflit : les deux lignes restent
                else:
                    self.assertEqual(pks, {model.SINGLETON_ID})

    def test_eca03_q1_adopt_montre_la_difference_valide_et_journalise(self):
        EntitlementsSettings.get_solo()
        orphan = _make_orphan(EntitlementsSettings, enforce_quotas=False)
        label = f'payments.EntitlementsSettings={orphan.pk}'
        output = self.run_command('--dry-run', '--adopt', label)
        self.assertIn('enforce_quotas : True -> False', output)
        self.assertIn('CHANGEMENTS SENSIBLES', output)  # ECA-03-S : arrêt des quotas, signalé en tête
        self.assertTrue(plans_services.quotas_enforced())
        self.assertFalse(AuditLog.objects.exists())
        with self.assertRaises(CommandError):  # ECA-03-S : changement sensible refusé sans accord explicite
            self.run_command('--actor', self.superuser.email, '--adopt', label)
        self.assertTrue(plans_services.quotas_enforced())
        with mock.patch.object(EntitlementsSettings, 'full_clean', autospec=True,
                               side_effect=EntitlementsSettings.full_clean) as full_clean:
            output = self.run_command('--actor', self.superuser.email, '--allow-sensitive', '--adopt', label)
        self.assertTrue(full_clean.called)
        self.assertIn('enforce_quotas : True -> False', output)
        entry = AuditLog.objects.get(action='SETTINGS_ORPHAN_ADOPTED')
        self.assertIn('enforce_quotas : True -> False', entry.details)
        self.assertIn(str(orphan.pk), entry.details)
        self.assertEqual(list(EntitlementsSettings.objects.values_list('pk', flat=True)),
                         [EntitlementsSettings.SINGLETON_ID])
        self.assertTrue(quotas.has_room(ORG, self.org.pk, CAP_PUB, used=10_000))  # quotas coupés par l'adoption

    def test_eca03_q1_adopt_refuse_des_valeurs_invalides_sans_rien_ecrire(self):
        singleton = IdentitySettings.get_solo()
        orphan = _make_orphan(IdentitySettings, max_memberships_hard_limit=10)  # minimum 50
        with self.assertRaises(CommandError) as raised:
            self.run_command('--actor', self.superuser.email, '--adopt', f'identity.IdentitySettings={orphan.pk}')
        self.assertIn('refusées par le modèle', str(raised.exception))  # la validation, avant les droits
        self.assertEqual(IdentitySettings.get_solo().max_memberships_hard_limit,
                         singleton.max_memberships_hard_limit)
        self.assertTrue(IdentitySettings.objects.filter(pk=orphan.pk).exists())
        self.assertFalse(AuditLog.objects.filter(action__startswith='SETTINGS_').exists())

"""PERF-1b : budget de requêtes SQL de l'accueil agrégé (plafonds calibrés sur mesure réelle, jamais à relever sans accord)."""
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from . import services
from .tests import URL, HomeBase

# Cache partagé en mémoire (LocMem) : seules les lectures des domaines comptent.
# Mesure réelle : 30 requêtes à froid (47 sans le mémo de lecture), 0 à chaud. La cible de 25 du plan n'est pas
# atteinte : c'est une mesure, pas un choix ; le plafond reste à 30 et ne se relève pas sans accord.
COLD_MAX = 30
HOT_MAX = 3
SMALL_MAX = 6

# Vrai cache partagé (`DatabaseCache`, table `django_cache`, comme en production) : lectures et écritures du cache
# comptent aussi. Mesures réelles (voir `HomeDatabaseCacheBudgetTests`).
DB_HOT_MAX = 2  # jetons de génération (1 requête) + blocs (1 requête)
DB_COLD_MAX = 63  # 30 de calcul + 3 de lecture (dont la purge des blocs expirés) + 6 écritures d'environ 5
DB_EMPTY_MAX = 93  # table vide (premier accès, purge du cache) : création des 6 jetons en plus

DATABASE_CACHE = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'home-perf-default'},
    'shared': {'BACKEND': 'django.core.cache.backends.db.DatabaseCache', 'LOCATION': 'django_cache'},
}


class HomeQueryBudgetTests(HomeBase):
    def measure(self, url=URL, warm=False):
        if not warm:
            self.anon.get(url)  # crée une fois les réglages singletons (artefact de base de test vide)
            self.reset_cache()
        with CaptureQueriesContext(connection) as ctx:
            response = self.anon.get(url)
        self.assertEqual(response.status_code, 200, response.content)
        return len(ctx), response

    def test_cold_and_hot_budgets(self):
        self.populate()
        cold, response = self.measure()
        self.assertLessEqual(cold, COLD_MAX, f'{cold} requêtes à froid (plafond {COLD_MAX})')
        self.assertEqual(response.json()['blocks']['posts']['count'], 8)
        hot, _ = self.measure(warm=True)
        self.assertLessEqual(hot, HOT_MAX, f'{hot} requêtes à chaud (plafond {HOT_MAX})')

    def test_light_request_budget(self):
        self.populate()
        count, _ = self.measure(URL + '?blocks=categories,cities')
        self.assertLessEqual(count, SMALL_MAX)

    def test_constant_queries_when_data_grows(self):
        self.populate(offers=8, events=3, campaigns=3, jobs=3)
        base, _ = self.measure()
        self.populate(offers=20, events=5, campaigns=10, jobs=10)
        grown, response = self.measure()
        blocks = response.json()['blocks']
        self.assertEqual([blocks[b]['count'] for b in ('posts', 'events', 'campaigns', 'jobs')], [8, 3, 3, 3])
        self.assertLessEqual(grown, base)


@override_settings(CACHES=DATABASE_CACHE)
class HomeDatabaseCacheBudgetTests(HomeBase):
    """Même budget avec le moteur de production du cache `shared`. `DatabaseCache.set` coûte environ 5 requêtes
    (point de sauvegarde, comptage, lecture, écriture, libération) : un bloc recalculé est plus cher qu'en mémoire."""

    def setUp(self):
        call_command('createcachetable', verbosity=0)  # table créée dans la transaction du test (annulée à la fin)
        super().setUp()

    def count(self):
        with CaptureQueriesContext(connection) as ctx:
            response = self.anon.get(URL)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['blocks']['posts']['count'], 8)
        return len(ctx)

    def test_cold_and_hot_budgets_with_database_cache(self):
        self.populate()
        # Blocs écrits déjà expirés : la requête mesurée les trouve périmés (jetons présents), comme en production.
        with mock.patch.object(services, 'HOME_CACHE_TTL', -100):
            self.count()
        cold = self.count()
        hot = self.count()
        self.reset_cache()
        empty = self.count()
        self.assertLessEqual(cold, DB_COLD_MAX, f'{cold} requêtes à froid (plafond {DB_COLD_MAX})')
        self.assertLessEqual(hot, DB_HOT_MAX, f'{hot} requêtes à chaud (plafond {DB_HOT_MAX})')
        self.assertLessEqual(empty, DB_EMPTY_MAX, f'{empty} requêtes table vide (plafond {DB_EMPTY_MAX})')

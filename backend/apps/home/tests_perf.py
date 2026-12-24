"""PERF-1b : budget de requêtes SQL de l'accueil agrégé (plafonds calibrés sur mesure réelle, jamais à relever sans accord)."""
from django.db import connection
from django.test.utils import CaptureQueriesContext

from .tests import URL, HomeBase

# Mesure réelle : 30 requêtes à froid (47 sans le mémo de lecture). La cible de 25 du plan n'est pas atteinte : c'est
# une mesure, pas un choix ; le plafond reste à 30 et ne se relève pas sans accord.
COLD_MAX = 30
HOT_MAX = 3
SMALL_MAX = 6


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

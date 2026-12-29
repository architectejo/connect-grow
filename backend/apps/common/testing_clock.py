"""Horloge de test strictement croissante.

Sur un poste à horloge grossière (Windows, environ 15 ms), deux écritures successives peuvent recevoir
le même `created_at` : l'ordre d'un `order_by('created_at')` ou le résultat d'un `latest()` devient alors
arbitraire. Sous ce mixin, chaque appel à `timezone.now()` rend un instant strictement postérieur au
précédent : « la dernière entrée » est bien la dernière écrite, sans assouplir les assertions.
"""
from datetime import timedelta
from unittest import mock

from django.utils import timezone


def strictly_increasing(clock):
    """Enveloppe `clock` pour qu'il ne rende jamais deux fois le même instant."""
    last = None

    def now():
        nonlocal last
        value = clock()
        if last is not None and value <= last:
            value = last + timedelta(microseconds=1)
        last = value
        return value

    return now


class OrderedClockMixin:
    """À placer avant `TestCase` dans les bases : couvre `setUpTestData`, `setUp` et les tests.

    Les champs déclarés avec `default=timezone.now` gardent l'horloge réelle (référence prise à l'import).
    """

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(mock.patch('django.utils.timezone.now', strictly_increasing(timezone.now)))
        super().setUpClass()

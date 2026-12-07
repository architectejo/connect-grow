"""Fondations communes L1-11-C0 : verrou portable, erreurs codées `extra`, Idempotency-Key, DJANGO_ENV."""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.db import connections, models, transaction
from django.test import SimpleTestCase, TestCase
from drf_spectacular.generators import SchemaGenerator
from rest_framework import status
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from apps.common.exception_handler import CodedAPIException, exception_handler
from apps.common.openapi import (
    IDEMPOTENCY_HEADER_NAME, IDEMPOTENCY_KEY_PARAMETER, IDEMPOTENCY_MAX_LENGTH, IDEMPOTENCY_MIN_LENGTH,
)
from apps.common.locking import LockModelInvalid, LockOutsideTransaction, LockTargetMissing, lock_row


class LockProbe(models.Model):
    """Modèle jetable (table créée par les tests dans une base fichier dédiée, aucune migration)."""

    counter = models.IntegerField(default=0)
    lock_seq = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = 'common'


LOCK_DB = 'lockdb'


class LockRowTests(unittest.TestCase):
    """unittest pur (les garde-fous de SimpleTestCase interdisent un alias hors `default`).
    Base SQLite *fichier* temporaire propre à ces tests : la base mémoire des tests est partagée en
    « shared cache » et ne reproduit pas le comportement de verrouillage du fichier utilisé en réalité."""

    @classmethod
    def setUpClass(cls):
        cls._dir = tempfile.mkdtemp(prefix='connecteplus-lock-')
        config = connections.configure_settings({'default': connections.settings['default'], LOCK_DB: {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': os.path.join(cls._dir, 'lock.sqlite3'),
            'OPTIONS': {'timeout': 30},
        }})
        connections.settings[LOCK_DB] = config[LOCK_DB]
        with connections[LOCK_DB].schema_editor() as editor:
            editor.create_model(LockProbe)

    @classmethod
    def tearDownClass(cls):
        connections[LOCK_DB].close()
        del connections[LOCK_DB]
        connections.settings.pop(LOCK_DB, None)
        shutil.rmtree(cls._dir, ignore_errors=True)

    def setUp(self):
        self.probe = LockProbe.objects.using(LOCK_DB).create()

    def tearDown(self):
        LockProbe.objects.using(LOCK_DB).all().delete()

    def _probe_row(self):
        return LockProbe.objects.using(LOCK_DB).get(pk=self.probe.pk)

    def test_lock_increments_lock_seq(self):
        for _ in range(2):
            with transaction.atomic(using=LOCK_DB):
                lock_row(LockProbe, self.probe.pk, using=LOCK_DB)
        self.assertEqual(self._probe_row().lock_seq, 2)

    def test_missing_row_raises(self):
        with transaction.atomic(using=LOCK_DB):
            with self.assertRaises(LockTargetMissing):
                lock_row(LockProbe, 999999, using=LOCK_DB)

    def test_model_without_lock_seq_raises_explicit_error(self):
        class NoSeq(models.Model):
            class Meta:
                app_label = 'common'

        with transaction.atomic(using=LOCK_DB):
            with self.assertRaisesRegex(LockModelInvalid, 'lock_seq'):
                lock_row(NoSeq, 1, using=LOCK_DB)

    def test_outside_transaction_refused(self):
        with self.assertRaises(LockOutsideTransaction):
            lock_row(LockProbe, self.probe.pk, using=LOCK_DB)

    def test_lock_serializes_read_modify_write(self):
        """Lecture-incrément-écriture (avec une pause qui élargit la fenêtre de course) : sous verrou,
        aucune incrémentation n'est perdue. `test_without_lock_loses_updates` prouve que le test détecte la course."""
        self.assertEqual(self._run_workers(use_lock=True), (6, []))
        self.assertEqual(self._probe_row().lock_seq, 6)

    def test_without_lock_loses_updates(self):
        """Témoin : sans verrou la course existe (sinon le test de sérialisation ne prouverait rien)."""
        counter, _errors = self._run_workers(use_lock=False)
        self.assertLess(counter, 6)

    def _run_workers(self, use_lock, workers=6):
        errors = []
        barrier = threading.Barrier(workers)

        def work():
            try:
                barrier.wait(timeout=10)
                if use_lock:
                    with transaction.atomic(using=LOCK_DB):
                        lock_row(LockProbe, self.probe.pk, using=LOCK_DB)
                        self._increment()
                else:
                    self._increment()  # autocommit : lecture puis écriture sans verrou
            except Exception as exc:  # noqa: BLE001 - remonté par l'assertion appelante
                errors.append(repr(exc))
            finally:
                connections.close_all()

        threads = [threading.Thread(target=work) for _ in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in threads), "threads bloqués")
        return self._probe_row().counter, errors

    def _increment(self):
        value = self._probe_row().counter
        time.sleep(0.05)
        LockProbe.objects.using(LOCK_DB).filter(pk=self.probe.pk).update(counter=value + 1)


class CodedAPIExceptionExtraTests(SimpleTestCase):
    def _respond(self, exc):
        class V(APIView):
            authentication_classes = []
            permission_classes = []

            def get(self, request):
                raise exc

        request = APIRequestFactory().get('/x')
        with mock.patch('rest_framework.views.APIView.get_exception_handler',
                        return_value=exception_handler):
            return V.as_view()(request)

    def test_backward_compatible_format(self):
        response = self._respond(CodedAPIException("Refusé.", 'refused'))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {'detail': "Refusé.", 'code': 'refused'})

    def test_extra_fields_added_to_body(self):
        response = self._respond(CodedAPIException(
            "Un achat est déjà ouvert.", 'purchase_already_open',
            status_code=status.HTTP_409_CONFLICT, extra={'purchase_id': 'abc', 'retry': False},
        ))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['detail'], "Un achat est déjà ouvert.")
        self.assertEqual(response.data['code'], 'purchase_already_open')
        self.assertEqual(response.data['purchase_id'], 'abc')
        self.assertIs(response.data['retry'], False)

    def test_extra_cannot_override_detail_or_code(self):
        for key in ('detail', 'code'):
            with self.assertRaises(ValueError):
                CodedAPIException("x", 'c', extra={key: 'y'})

    def test_extra_refused_when_detail_is_not_a_string(self):
        for detail in ({'champ': ['Invalide.']}, ['Invalide.']):
            with self.assertRaises(ValueError):
                CodedAPIException(detail, 'c', extra={'k': 1})
        # Sans `extra`, un detail structuré reste accepté.
        CodedAPIException({'champ': ['Invalide.']}, 'c')

    def test_wait_still_works_with_extra(self):
        response = self._respond(CodedAPIException("Lent.", 'slow', status_code=429, wait=7, extra={'k': 1}))
        self.assertEqual(response['Retry-After'], '7')
        self.assertEqual(response.data['k'], 1)


class IdempotencyHeaderTests(TestCase):
    def test_cors_allows_idempotency_key(self):
        self.assertIn('idempotency-key', [h.lower() for h in settings.CORS_ALLOW_HEADERS])
        self.assertIn('x-context', settings.CORS_ALLOW_HEADERS)

    def test_openapi_idempotency_key_parameter_is_required_header_with_length_bounds(self):
        param = IDEMPOTENCY_KEY_PARAMETER
        self.assertEqual(param.name, 'Idempotency-Key')
        self.assertEqual(param.name, IDEMPOTENCY_HEADER_NAME)
        self.assertEqual(param.location, 'header')
        self.assertTrue(param.required)
        self.assertEqual(param.type['type'], 'string')
        self.assertEqual((param.type['minLength'], param.type['maxLength']), (8, 64))
        self.assertEqual((IDEMPOTENCY_MIN_LENGTH, IDEMPOTENCY_MAX_LENGTH), (8, 64))

    def test_openapi_has_no_dead_idempotency_component(self):
        schema = SchemaGenerator().get_schema(request=None, public=True)
        self.assertNotIn('IdempotencyKey', schema['components'].get('parameters', {}))


class DjangoEnvTests(SimpleTestCase):
    BACKEND_DIR = Path(__file__).resolve().parents[2]

    def _load(self, **env):
        """Charge `backend.settings` dans un processus propre ; renvoie (code, sortie)."""
        clean = {k: v for k, v in os.environ.items() if k not in ('DJANGO_ENV', 'DJANGO_SETTINGS_MODULE')}
        clean.update({'SECRET_KEY': 'unit-test-secret', 'DB_ENGINE': 'sqlite'})
        clean.update(env)
        code = "import backend.settings as s; print('ENV=' + s.DJANGO_ENV)"
        # cwd sans .env pertinent : load_dotenv ne remplace jamais une variable déjà définie ;
        # on neutralise DJANGO_ENV du .env en le fixant explicitement quand on teste une valeur.
        result = subprocess.run(
            [sys.executable, '-c', code], cwd=self.BACKEND_DIR, env=clean,
            capture_output=True, text=True, timeout=60,
        )
        return result.returncode, result.stdout + result.stderr

    def test_test_runner_uses_test_env(self):
        self.assertEqual(settings.DJANGO_ENV, 'test')

    def test_explicit_values_accepted(self):
        for value in ('dev', 'test', 'production', ' Production '):
            code, out = self._load(DJANGO_ENV=value)
            self.assertEqual(code, 0, out)
            self.assertIn(f'ENV={value.strip().lower()}', out)

    def test_invalid_value_stops_startup(self):
        code, out = self._load(DJANGO_ENV='staging')
        self.assertNotEqual(code, 0)
        self.assertIn('DJANGO_ENV', out)

    def test_empty_value_defaults_to_production(self):
        code, out = self._load(DJANGO_ENV='')
        self.assertEqual(code, 0, out)
        self.assertIn('ENV=production', out)

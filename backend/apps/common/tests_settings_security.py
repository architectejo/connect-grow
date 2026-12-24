"""S-DONNÉES-1 : cohérence d'environnement au démarrage et accès à /admin/."""
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase, TestCase, override_settings

BACKEND = Path(__file__).resolve().parents[2]
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'admin-sec'}}


def load_settings(**env):
    """Importe `backend.settings` dans un processus propre avec l'environnement donné ; renvoie (code, sortie)."""
    full = {k: v for k, v in os.environ.items() if k not in ('DJANGO_ENV', 'DEBUG', 'ALLOWED_HOSTS', 'SECRET_KEY')}
    full.update({'SECRET_KEY': 'x' * 50, **env})
    done = subprocess.run(
        [sys.executable, '-I', '-c', 'import sys; sys.path.insert(0, "."); import backend.settings'],
        cwd=BACKEND, env=full, capture_output=True, text=True,
    )
    return done.returncode, done.stderr


class EnvironmentCoherenceTests(SimpleTestCase):
    def test_dev_with_a_public_host_is_refused(self):
        code, err = load_settings(DJANGO_ENV='dev', DEBUG='True', ALLOWED_HOSTS='localhost,api.connecteplus.cd')
        self.assertNotEqual(code, 0)
        self.assertIn('DJANGO_ENV=dev', err)

    def test_test_with_a_public_host_is_refused(self):
        code, err = load_settings(DJANGO_ENV='test', DEBUG='False', ALLOWED_HOSTS='localhost,api.connecteplus.cd')
        self.assertNotEqual(code, 0)
        self.assertIn('DJANGO_ENV=test', err)
        self.assertEqual(load_settings(DJANGO_ENV='test', DEBUG='False', ALLOWED_HOSTS='localhost,127.0.0.1')[0], 0)

    def test_debug_with_production_is_refused(self):
        code, err = load_settings(DJANGO_ENV='production', DEBUG='True', ALLOWED_HOSTS='api.connecteplus.cd')
        self.assertNotEqual(code, 0)
        self.assertIn('DEBUG=True', err)

    def test_valid_combinations_start(self):
        self.assertEqual(load_settings(DJANGO_ENV='dev', DEBUG='True', ALLOWED_HOSTS='localhost,127.0.0.1')[0], 0)
        self.assertEqual(load_settings(DJANGO_ENV='production', DEBUG='False', ALLOWED_HOSTS='api.connecteplus.cd')[0], 0)

    def test_admin_is_off_by_default_outside_dev(self):
        code, _ = load_settings(DJANGO_ENV='production', DEBUG='False', ALLOWED_HOSTS='api.connecteplus.cd')
        self.assertEqual(code, 0)


@override_settings(CACHES=CACHES)
class AdminAccessTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_disabled_admin_is_a_404(self):
        with override_settings(ADMIN_ENABLED=False):
            self.assertEqual(self.client.get('/admin/login/').status_code, 404)

    def test_ip_restriction(self):
        with override_settings(ADMIN_ENABLED=True, ADMIN_ALLOWED_IPS=['10.0.0.9']):
            self.assertEqual(self.client.get('/admin/login/', REMOTE_ADDR='10.0.0.1').status_code, 404)
            self.assertEqual(self.client.get('/admin/login/', REMOTE_ADDR='10.0.0.9').status_code, 200)

    def test_login_posts_are_throttled_per_ip(self):
        with override_settings(ADMIN_ENABLED=True, ADMIN_ALLOWED_IPS=[], ADMIN_LOGIN_MAX_PER_HOUR=2):
            codes = [self.client.post('/admin/login/', {'username': 'a', 'password': 'b'}, REMOTE_ADDR='10.0.0.5').status_code
                     for _ in range(3)]
            self.assertEqual(codes[-1], 429)
            self.assertNotIn(429, codes[:2])
            self.assertNotEqual(
                self.client.post('/admin/login/', {'username': 'a', 'password': 'b'}, REMOTE_ADDR='10.0.0.6').status_code, 429,
            )

"""PERF-1b : accueil public agrégé `GET /api/v1/home/` (contrat, cache, erreurs partielles, absence de personnalisation)."""
import io
import json
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle, SimpleRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from apps.campaigns.models import Campaign
from apps.catalog.models import Commune
from apps.events.tests import EventsBase
from apps.jobs.models import JobOffer
from apps.marketplace.models import Favorite
from apps.platform_core.services import publish_event
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .views import HomeView

LOCMEM = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'home-default'},
    'shared': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'home-shared'},
}
URL = '/api/v1/home/'


def shared_cache():
    return services.caches[services.CACHE_ALIAS]


def cached(block, origin='http:testserver'):
    """Entrée qui serait servie pour `block` et `origin` sous le jeton de génération courant (None : absente)."""
    generation = shared_cache().get(services.generation_key(block))
    if generation is None:
        return None
    return shared_cache().get(services.cache_key(block, origin, generation))


@override_settings(CACHES=LOCMEM)
class HomeBase(EventsBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        services.caches[services.CACHE_ALIAS].clear()

    def make_campaign(self, **fields):
        values = dict(
            organization_id=self.org.pk, created_by_id=self.owner.pk, title='Des livres', description='Campagne fictive.',
            funds_use='Livres.', goal_amount=1000, currency='USD', ends_at=timezone.now() + timedelta(days=20),
            status=Campaign.ACTIVE, published_at=timezone.now(),
        )
        values.update(fields)
        return Campaign.objects.create(**values)

    def make_job(self, **fields):
        values = {
            'organization_id': self.org.pk, 'title': 'Menuisier', 'contract_type': 'CDI', 'description': 'Meubles.',
            'deadline': timezone.now() + timedelta(days=10), 'published_at': timezone.now(),
        }
        values.update(fields)
        return JobOffer.objects.create(**values)

    def populate(self, offers=8, events=3, campaigns=3, jobs=3):
        for i in range(offers):
            self.make_offer(title=f'Offre numéro {i}')
        for _ in range(events):
            self.create_event()
        for _ in range(campaigns):
            self.make_campaign()
        for _ in range(jobs):
            self.make_job()

    def reset_cache(self):
        services.caches[services.CACHE_ALIAS].clear()


class ContractTests(HomeBase):
    def test_full_contract_and_sizes(self):
        self.populate(offers=10, events=5, campaigns=5, jobs=5)
        Commune.objects.create(city=self.city, name='Limete')
        response = self.anon.get(URL)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(set(body), {'generated_at', 'blocks'})
        self.assertEqual(list(body['blocks']), list(services.BLOCKS))
        for name, block in body['blocks'].items():
            self.assertEqual(block['status'], 'ok', name)
            self.assertNotIn('code', block)
            self.assertEqual(block['count'], len(block['results']))
        blocks = body['blocks']
        self.assertEqual([len(blocks[b]['results']) for b in ('posts', 'events', 'campaigns', 'jobs')], [8, 3, 3, 3])
        self.assertEqual(len(blocks['categories']['results']), 1)
        self.assertEqual(len(blocks['cities']['results'][0]['communes']), 2)

    def test_items_have_the_shape_of_public_lists(self):
        self.populate(offers=2, events=1, campaigns=1, jobs=1)
        blocks = self.anon.get(URL).json()['blocks']
        lists = {
            'categories': self.anon.get('/api/v1/marketplace/categories/').json(),
            'cities': self.anon.get('/api/v1/marketplace/cities/').json(),
            'posts': self.anon.get('/api/v1/marketplace/posts/?ordering=-visibility_score').json(),
            'events': self.anon.get('/api/v1/events/?when=upcoming').json()['results'],
            'campaigns': self.anon.get('/api/v1/campaigns/?status=active').json()['results'],
            'jobs': self.anon.get('/api/v1/jobs/offers/').json()['results'],
        }
        for name, rows in lists.items():
            self.assertTrue(rows, name)
            self.assertEqual(set(blocks[name]['results'][0]), set(rows[0]), name)
        self.assertEqual(blocks['events']['results'], lists['events'])
        self.assertEqual(blocks['jobs']['results'], lists['jobs'])
        self.assertEqual(blocks['categories']['results'], lists['categories'])

    def test_empty_blocks_are_valid(self):
        blocks = self.anon.get(URL).json()['blocks']
        for name in ('posts', 'events', 'campaigns', 'jobs'):
            self.assertEqual(blocks[name], {'status': 'ok', 'count': 0, 'results': []})

    def test_blocks_parameter(self):
        self.populate(offers=1, events=0, campaigns=0, jobs=0)
        body = self.anon.get(URL + '?blocks=posts,posts,categories').json()
        self.assertEqual(list(body['blocks']), ['categories', 'posts'])

    def test_invalid_blocks(self):
        for value in ('unknown', 'posts,nope', ''):
            response = self.anon.get(URL, {'blocks': value})
            self.assertEqual(response.status_code, 400, value)
            self.assertIn('blocks', response.json())  # erreur par champ, comme les autres listes publiques

    def test_only_read_methods(self):
        self.assertEqual(self.anon.post(URL, {}, format='json').status_code, 405)

    def test_no_sponsored_nor_trust_score(self):
        self.populate(offers=2, events=0, campaigns=0, jobs=0)
        text = json.dumps(self.anon.get(URL).json())
        self.assertNotIn('trust_score', text)
        for post in self.anon.get(URL).json()['blocks']['posts']['results']:
            self.assertFalse(post.get('is_sponsored'))


class PrivacyTests(HomeBase):
    def test_hidden_content_never_appears(self):
        visible = self.make_offer(title='Offre visible')
        hidden = self.make_offer(title='Offre masquée', is_active=False)
        deleted = self.make_offer(title='Offre supprimée', is_deleted=True)
        self.make_job(title='Emploi expiré', deadline=timezone.now() - timedelta(days=1))
        self.make_campaign(status=Campaign.DRAFT, title='Brouillon')
        self.create_event(published=False)
        blocks = self.anon.get(URL).json()['blocks']
        ids = {p['id'] for p in blocks['posts']['results']}
        self.assertEqual(ids, {str(visible.pk)})
        self.assertNotIn(str(hidden.pk), ids | {str(deleted.pk)})
        for name in ('events', 'campaigns', 'jobs'):
            self.assertEqual(blocks[name]['count'], 0, name)

    def test_blocked_organization_content_is_hidden(self):
        self.populate(offers=0, events=1, campaigns=1, jobs=1)
        self.org.public_visibility_blocked = True
        self.org.save()
        blocks = self.anon.get(URL).json()['blocks']
        for name in ('events', 'campaigns', 'jobs'):
            self.assertEqual(blocks[name]['count'], 0, name)

    def test_no_contact_data_in_payload(self):
        self.populate(offers=1, events=1, campaigns=1, jobs=1)
        text = self.anon.get(URL).content.decode()
        for marker in ('owner@example.com', 'seller@example.com', '+243'):
            self.assertNotIn(marker, text)

    def test_response_ignores_authorization_and_never_personalizes(self):
        offer = self.make_offer()
        Favorite.objects.create(user=self.buyer, offer=offer)
        anonymous = self.anon.get(URL)
        token = str(RefreshToken.for_user(self.buyer).access_token)
        with_token = self.anon.get(URL, HTTP_AUTHORIZATION=f'Bearer {token}')
        stale = self.anon.get(URL, HTTP_AUTHORIZATION='Bearer jeton.perime.invalide')
        for response in (with_token, stale):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['blocks'], anonymous.json()['blocks'])
        posts = with_token.json()['blocks']['posts']['results']
        self.assertEqual(len(posts), 1)
        self.assertIs(posts[0]['is_favorited'], False)
        self.assertNotIn('distance_km', posts[0])
        self.assertIn('private', with_token['Cache-Control'])
        self.assertNotIn('public', with_token['Cache-Control'])


class HeadersTests(HomeBase):
    def test_public_cache_etag_and_304(self):
        self.populate(offers=1, events=0, campaigns=0, jobs=0)
        response = self.anon.get(URL)
        self.assertIn('public', response['Cache-Control'])
        self.assertIn('max-age=60', response['Cache-Control'])
        etag = response['ETag']
        self.assertTrue(etag)
        again = self.anon.get(URL, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(again.status_code, 304)

    def test_error_block_is_no_store(self):
        with mock.patch('apps.events.services.public_home_events', side_effect=RuntimeError('secret technique')):
            response = self.anon.get(URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertNotIn('public', response['Cache-Control'])
        self.assertNotIn('secret technique', response.content.decode())


class PartialFailureTests(HomeBase):
    def test_one_block_fails_others_survive_and_error_is_not_cached(self):
        self.populate(offers=1, events=1, campaigns=0, jobs=0)
        with mock.patch('apps.events.services.public_home_events', side_effect=RuntimeError('boom')):
            blocks = self.anon.get(URL).json()['blocks']
        self.assertEqual(blocks['events'], {'status': 'error', 'count': 0, 'results': [], 'code': 'block_unavailable'})
        self.assertEqual(blocks['posts']['status'], 'ok')
        self.assertEqual(blocks['posts']['count'], 1)
        # Le bloc en erreur n'a pas été mis en cache : il est recalculé et redevient correct.
        blocks = self.anon.get(URL).json()['blocks']
        self.assertEqual(blocks['events']['status'], 'ok')
        self.assertEqual(blocks['events']['count'], 1)

    def test_all_blocks_failing_gives_503(self):
        with mock.patch.dict(services.LOADERS, {b: mock.Mock(side_effect=RuntimeError('x')) for b in services.BLOCKS}):
            response = self.anon.get(URL)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['code'], 'home_unavailable')
        self.assertEqual(response['Retry-After'], '10')
        self.assertIn('no-store', response['Cache-Control'])

    def test_requested_blocks_all_failing_gives_503_even_if_others_would_work(self):
        with mock.patch('apps.events.services.public_home_events', side_effect=RuntimeError('x')):
            response = self.anon.get(URL + '?blocks=events')
        self.assertEqual(response.status_code, 503)

    def test_cache_outage_is_ignored(self):
        self.make_offer()
        broken = mock.Mock()
        for method in ('get_many', 'set_many', 'add'):
            getattr(broken, method).side_effect = RuntimeError('table verrouillée')
        with mock.patch.object(services, 'caches', {services.CACHE_ALIAS: broken}), \
                self.assertLogs('apps.home.services', 'WARNING') as logs:
            response = self.anon.get(URL)
            self.assertFalse(services.invalidate())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['blocks']['posts']['count'], 1)
        broken.set_many.assert_not_called()  # jetons illisibles : aucune écriture tentée
        self.assertIn('Jetons de génération', logs.output[0])
        self.assertIn('non invalidé', logs.output[1])

    def test_write_failure_is_logged_apart_and_response_still_served(self):
        self.make_offer()
        with mock.patch.object(shared_cache(), 'set_many', side_effect=RuntimeError('base verrouillée')), \
                self.assertLogs('apps.home.services', 'WARNING') as logs:
            response = self.anon.get(URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['blocks']['posts']['count'], 1)
        self.assertEqual(len(logs.output), 1)
        self.assertIn('non écrits dans le cache', logs.output[0])
        self.assertIsNone(cached('posts'))

    def test_silently_ignored_invalidation_is_reported(self):
        """`DatabaseCache.set` avale les erreurs de base : l'invalidation vérifie que le jeton a changé."""
        self.make_offer()
        self.anon.get(URL)
        with mock.patch.object(shared_cache(), 'set_many', return_value=[]), \
                self.assertLogs('apps.home.services', 'WARNING') as logs:
            self.assertFalse(services.invalidate(('posts',)))
            with self.assertRaises(CommandError):
                call_command('clear_home_cache', stdout=io.StringIO())
        self.assertIn('jeton(s) inchangé(s)', logs.output[0])
        self.assertIsNotNone(cached('posts'))


@override_settings(ALLOWED_HOSTS=['testserver', 'a.example', 'b.example'])
class OriginTests(HomeBase):
    def test_two_canonical_hosts_have_separate_entries_and_urls(self):
        self.make_offer()
        first = self.anon.get(URL, HTTP_HOST='a.example').json()['blocks']['posts']['results'][0]
        second = self.anon.get(URL, HTTP_HOST='b.example').json()['blocks']['posts']['results'][0]
        self.assertIn('a.example', json.dumps(first))
        self.assertNotIn('b.example', json.dumps(first))
        self.assertIn('b.example', json.dumps(second))
        self.assertNotIn('a.example', json.dumps(second))
        again = self.anon.get(URL, HTTP_HOST='a.example').json()['blocks']['posts']['results'][0]
        self.assertEqual(again, first)
        self.assertEqual(cached('posts', 'http:a.example')['results'][0], first)
        self.assertEqual(cached('posts', 'http:b.example')['results'][0], second)

    def test_host_variants_are_computed_without_any_cache_write(self):
        self.make_offer()
        shared = shared_cache()
        variants = ('A.EXAMPLE', 'a.example:0001', 'a.example.', 'a.example:99999', 'a.example:' + '9' * 300)
        with mock.patch.object(shared, 'set_many', wraps=shared.set_many) as set_many, \
                mock.patch.object(shared, 'set', wraps=shared.set) as set_one, \
                mock.patch.object(shared, 'add', wraps=shared.add) as add, \
                mock.patch.object(shared, 'get_many', wraps=shared.get_many) as get_many:
            for host in variants:
                response = self.anon.get(URL, HTTP_HOST=host)
                self.assertEqual(response.status_code, 200, host)
                posts = response.json()['blocks']['posts']
                self.assertEqual(posts['count'], 1, host)
                self.assertIn(f'http://{host}/', json.dumps(posts), host)  # calculé pour cet en-tête, pas mélangé
            for spy in (set_many, set_one, add, get_many):
                spy.assert_not_called()
            self.anon.get(URL, HTTP_HOST='a.example')  # témoin : la forme canonique, elle, est mise en cache
            set_many.assert_called_once()
        self.assertIsNotNone(cached('posts', 'http:a.example'))

    def test_canonical_origin_rules(self):
        request = mock.Mock(scheme='https')
        cases = {
            'a.example': 'https:a.example', 'a.example:8443': 'https:a.example:8443', '[::1]:8000': 'https:[::1]:8000',
            'A.example': None, 'a.example.': None, 'a.example:0443': None, 'a.example:65536': None,
            'a..example': None, 'x' * 101: None,
        }
        for host, expected in cases.items():
            request.get_host.return_value = host
            self.assertEqual(services.cacheable_origin(request), expected, host)

    def test_secure_request_uses_https_key_and_urls(self):
        self.make_offer()
        posts = self.anon.get(URL, secure=True).json()['blocks']['posts']
        text = json.dumps(posts)
        self.assertIn('https://testserver/', text)
        self.assertNotIn('http://testserver/', text)
        self.assertEqual(cached('posts', 'https:testserver'), {**posts, 'generated_at': mock.ANY})
        self.assertIsNone(cached('posts', 'http:testserver'))
        plain = json.dumps(self.anon.get(URL).json()['blocks']['posts'])
        self.assertIn('http://testserver/', plain)
        self.assertNotIn('https://testserver', plain)

    def test_invalidation_works_for_every_origin(self):
        self.make_offer()
        self.anon.get(URL, HTTP_HOST='a.example')
        self.anon.get(URL, HTTP_HOST='b.example')
        self.make_offer(title='Seconde offre')
        self.assertTrue(services.invalidate(('posts',)))
        for origin in ('http:a.example', 'http:b.example'):
            self.assertIsNone(cached('posts', origin), origin)
            self.assertIsNotNone(cached('categories', origin), origin)
        for host in ('a.example', 'b.example'):
            self.assertEqual(self.anon.get(URL, HTTP_HOST=host).json()['blocks']['posts']['count'], 2, host)

    def test_lost_generation_token_never_serves_an_invalidated_block(self):
        self.make_offer()
        self.anon.get(URL)
        shared = shared_cache()
        old_generation = shared.get(services.generation_key('posts'))
        stale = services.cache_key('posts', 'http:testserver', old_generation)
        self.make_offer(title='Seconde offre')
        self.assertTrue(services.invalidate(('posts',)))
        shared.delete(services.generation_key('posts'))  # jeton perdu (purge du cache partagé)
        self.assertEqual(shared.get(stale)['count'], 1)  # l'ancienne entrée existe encore physiquement...
        self.assertEqual(self.anon.get(URL).json()['blocks']['posts']['count'], 2)  # ...mais n'est jamais servie
        self.assertNotIn(shared.get(services.generation_key('posts')), (None, old_generation))

    def test_block_computed_during_an_invalidation_is_not_served_afterwards(self):
        self.make_offer()
        real = services.LOADERS['posts']
        calls = []

        def racing(request):
            rows = real(request)
            calls.append(request)
            if len(calls) == 1:
                services.invalidate(('posts',))  # invalidation concurrente pendant le calcul du bloc
            return rows

        with mock.patch.dict(services.LOADERS, {'posts': racing}):
            self.anon.get(URL)
            self.anon.get(URL)  # le bloc calculé avant l'invalidation est sous l'ancien jeton : recalculé
            self.anon.get(URL)  # puis servi par le cache
        self.assertEqual(len(calls), 2)


class CacheAndInvalidationTests(HomeBase):
    def test_blocks_are_cached_per_block_with_versioned_key(self):
        self.make_offer()
        self.anon.get(URL)
        for block in services.BLOCKS:
            self.assertIsNotNone(cached(block), block)
            generation = shared_cache().get(services.generation_key(block))
            self.assertTrue(services.cache_key(block, 'http:testserver', generation).startswith('home:v1:'))
        self.make_offer(title='Seconde offre')
        self.assertEqual(self.anon.get(URL).json()['blocks']['posts']['count'], 1)  # servi par le cache
        out = io.StringIO()
        call_command('clear_home_cache', stdout=out)
        self.assertIn('vidé', out.getvalue())
        self.assertEqual(self.anon.get(URL).json()['blocks']['posts']['count'], 2)

    def test_status_change_event_clears_content_blocks_only(self):
        self.make_offer()
        self.anon.get(URL)
        with transaction.atomic():
            publish_event(
                'identity.seller_context_status_changed', aggregate_type='organization', aggregate_id=self.org.pk,
                payload={'context_type': 'ORGANIZATION', 'context_id': str(self.org.pk), 'reason': 'test', 'actor_id': None},
            )
        dispatch_outbox_now()
        for block in ('posts', 'events', 'jobs', 'campaigns'):
            self.assertIsNone(cached(block), block)
        for block in ('categories', 'cities'):
            self.assertIsNotNone(cached(block), block)

    def test_subscribers_are_registered(self):
        from apps.platform_core import registry
        for name in ('home.invalidate_on_seller_status', 'home.invalidate_on_event_cancelled',
                     'home.invalidate_on_event_postponed', 'home.invalidate_on_event_unlisted',
                     'home.invalidate_on_event_photo_changed'):
            self.assertIsNotNone(registry.get_subscriber(name), name)

    def test_event_cancellation_clears_events_block(self):
        event = self.create_event()
        self.anon.get(URL)
        self.assertIsNotNone(cached('events'))
        with transaction.atomic():
            publish_event(
                'events.event_cancelled', aggregate_type='event', aggregate_id=event.pk,
                payload={'event_id': str(event.pk)},
            )
        dispatch_outbox_now()
        self.assertIsNone(cached('events'))
        self.assertIsNotNone(cached('posts'))


class ThrottleTests(HomeBase):
    def test_default_anonymous_limit_and_home_scope_both_apply(self):
        self.assertEqual(HomeView.throttle_classes, [AnonRateThrottle, ScopedRateThrottle])
        self.assertEqual(HomeView.throttle_scope, 'home')
        self.assertEqual(SimpleRateThrottle.THROTTLE_RATES['home'], '600/hour')
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'home': '2/hour'}):
            codes = [self.anon.get(URL, REMOTE_ADDR='10.8.8.1') for _ in range(3)]
            other = self.anon.get(URL, REMOTE_ADDR='10.8.8.2').status_code
        self.assertEqual(([r.status_code for r in codes], other), ([200, 200, 429], 200))
        self.assertTrue(codes[-1]['Retry-After'])
        cache.clear()
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'anon': '1/hour'}):
            codes = [self.anon.get(URL, REMOTE_ADDR='10.8.8.3').status_code for _ in range(2)]
        self.assertEqual(codes, [200, 429])

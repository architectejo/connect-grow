"""PERF-1b : recette QA de l'accueil agrégé `GET /api/v1/home/` (critères d'acceptation et cas limites).

Complète `tests.py` et `tests_perf.py` sans les dupliquer : paramètres de pagination ignorés, bords du paramètre
`blocks`, HEAD et méthodes refusées, `generated_at`, égalité stricte avec les listes publiques, ordre organique,
absence de clés privées, session et `X-Context`, invalidation par les vrais parcours (annulation, report, mise à la corbeille
et changement d'affiche d'un événement), événements d'organisation, borne de fraîcheur d'un retrait sans événement, limite de débit avec jeton,
OpenAPI.
"""
import json
import time
from datetime import datetime, timedelta
from unittest import mock

from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from apps.common.factories import make_test_image
from apps.marketplace import services as marketplace_services
from apps.marketplace.models import Favorite, Offer
from apps.platform_core.models import OutboxEvent
from apps.platform_core.services import publish_event
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .tests import URL, HomeBase, cached

CONTENT_BLOCKS = ('posts', 'events', 'campaigns', 'jobs')
# Clés qui ne doivent jamais apparaître dans l'accueil public (règle 10, règle 4, champs réservés au vendeur).
FORBIDDEN_KEYS = {
    'phone', 'phone_number', 'msisdn', 'email', 'whatsapp', 'whatsapp_url', 'address', 'exact_address', 'street',
    'latitude', 'longitude', 'lat', 'lng', 'gps', 'nif', 'rccm', 'id_number', 'kyc', 'members', 'legal_name',
    'is_hidden_by_moderation', 'distance_km', 'trust_score', 'confidence_score', 'password',
}


def all_keys(value):
    """Toutes les clés de dictionnaire, à toute profondeur."""
    if isinstance(value, dict):
        keys = set(value)
        for item in value.values():
            keys |= all_keys(item)
        return keys
    if isinstance(value, list):
        keys = set()
        for item in value:
            keys |= all_keys(item)
        return keys
    return set()


class Perf1bContractRecetteTests(HomeBase):
    def test_perf1b_sizes_are_not_overridable_by_client_params(self):
        self.populate(offers=10, events=4, campaigns=4, jobs=4)
        for query in ('?page_size=100&limit=50&page=2&count=99', '?blocks=posts,events,campaigns,jobs&page_size=100'):
            response = self.anon.get(URL + query)
            self.assertEqual(response.status_code, 200, query)
            blocks = response.json()['blocks']
            self.assertEqual([blocks[b]['count'] for b in CONTENT_BLOCKS], [8, 3, 3, 3], query)
            self.assertEqual([len(blocks[b]['results']) for b in CONTENT_BLOCKS], [8, 3, 3, 3], query)
        self.assertEqual(services.HOME_LIMITS, {'posts': 8, 'events': 3, 'campaigns': 3, 'jobs': 3})

    def test_perf1b_blocks_parameter_edges(self):
        for value in ('POSTS', 'posts,', ',', 'posts;events', 'x' * 5000):
            response = self.anon.get(URL, {'blocks': value})
            self.assertEqual(response.status_code, 400, value[:20])
            body = response.json()
            self.assertEqual(list(body), ['blocks'], value[:20])
            self.assertNotIn('xxxx', response.content.decode())  # la valeur reçue n'est jamais renvoyée
        # L'ordre demandé est sans effet : ordre canonique de la réponse.
        body = self.anon.get(URL, {'blocks': 'jobs,categories,events'}).json()
        self.assertEqual(list(body['blocks']), ['categories', 'events', 'jobs'])

    def test_perf1b_head_and_refused_methods(self):
        head = self.anon.head(URL)
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.content, b'')
        self.assertIn('public', head['Cache-Control'])
        for method in ('post', 'put', 'patch', 'delete'):
            response = getattr(self.anon, method)(URL, {}, format='json')
            self.assertEqual(response.status_code, 405, method)
            self.assertEqual(response.json()['code'], 'method_not_allowed', method)
            self.assertNotIn('public', response.get('Cache-Control', ''), method)

    def test_perf1b_generated_at_is_the_oldest_block_in_utc(self):
        self.make_offer()
        self.anon.get(URL, {'blocks': 'categories'})  # bloc `categories` mis en cache en premier
        oldest = cached('categories')['generated_at']
        body = self.anon.get(URL).json()
        self.assertEqual(body['generated_at'], oldest)
        self.assertLess(oldest, cached('posts')['generated_at'])
        parsed = datetime.fromisoformat(body['generated_at'].replace('Z', '+00:00'))
        self.assertEqual(parsed.utcoffset(), timedelta(0))
        for block in body['blocks'].values():
            self.assertNotIn('generated_at', block)

    def test_perf1b_posts_and_campaigns_equal_public_lists(self):
        for i, score in enumerate((3.0, 9.0, 1.0, 7.0, 5.0, 2.0, 8.0, 4.0, 6.0, 0.5)):
            self.make_offer(title=f'Offre classée {i}', visibility_score=score)
        for days in (30, 5, 12, 20):
            self.make_campaign(title=f'Campagne {days}', ends_at=timezone.now() + timedelta(days=days))
        blocks = self.anon.get(URL).json()['blocks']
        listed = self.anon.get('/api/v1/marketplace/posts/?ordering=-visibility_score').json()
        self.assertEqual(blocks['posts']['results'], listed[:8])
        campaigns = self.anon.get('/api/v1/campaigns/?status=active').json()['results']
        self.assertEqual(blocks['campaigns']['results'], campaigns[:3])

    def test_perf1b_posts_follow_organic_score_and_nothing_is_sponsored(self):
        scores = (3.0, 9.0, 1.0, 7.0, 5.0)
        for i, score in enumerate(scores):
            self.make_offer(title=f'Offre classée {i}', visibility_score=score)
        body = self.anon.get(URL).json()
        posts = body['blocks']['posts']['results']
        self.assertEqual([p['visibility_score'] for p in posts], sorted(scores, reverse=True))
        self.assertTrue(all(p['is_sponsored'] is False for p in posts))
        self.assertEqual(set(body['blocks']), set(services.BLOCKS))  # aucun bloc « sponsorisé »
        text = json.dumps(body).lower()
        self.assertNotIn('sponsoris', text)
        self.assertNotIn('trust', text)

    def test_perf1b_non_serializable_block_fails_alone(self):
        self.make_offer()
        with mock.patch.dict(services.LOADERS, {'jobs': lambda request: [object()]}):
            response = self.anon.get(URL)
        self.assertEqual(response.status_code, 200)
        blocks = response.json()['blocks']
        self.assertEqual(blocks['jobs'], {'status': 'error', 'count': 0, 'results': [], 'code': 'block_unavailable'})
        self.assertEqual(blocks['posts']['count'], 1)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIsNone(cached('jobs'))
        self.assertIsNotNone(cached('posts'))

    def test_perf1b_503_body_is_json_and_never_public(self):
        with mock.patch.dict(services.LOADERS, {'events': mock.Mock(side_effect=RuntimeError('trace interne')),
                                                'jobs': mock.Mock(side_effect=RuntimeError('trace interne'))}):
            response = self.anon.get(URL, {'blocks': 'events,jobs'})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(set(response.json()), {'detail', 'code'})
        self.assertEqual(response.json()['code'], 'home_unavailable')
        self.assertNotIn('trace interne', response.content.decode())
        self.assertNotIn('public', response['Cache-Control'])


class Perf1bPrivacyRecetteTests(HomeBase):
    def test_perf1b_no_private_key_anywhere_in_payload(self):
        self.populate(offers=2, events=1, campaigns=1, jobs=1)
        self.org.nif = 'NIF-SECRET-123'
        self.org.legal_name = 'Raison Sociale Secrète'
        self.org.save()
        response = self.anon.get(URL)
        body = response.json()
        self.assertEqual(all_keys(body) & FORBIDDEN_KEYS, set())
        text = response.content.decode()
        for marker in ('NIF-SECRET-123', 'Raison Sociale Secrète', '@example.com'):
            self.assertNotIn(marker, text)

    def test_perf1b_django_session_never_personalizes(self):
        offer = self.make_offer()
        Favorite.objects.create(user=self.buyer, offer=offer)
        self.client.force_login(self.buyer)  # cookie de session (ex. administration Django ouverte)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        post = response.json()['blocks']['posts']['results'][0]
        self.assertIs(post['is_favorited'], False)
        self.assertEqual(response.json()['blocks'], self.anon.get(URL).json()['blocks'])

    def test_perf1b_x_context_header_is_ignored_and_not_stored(self):
        self.make_offer()
        anonymous = self.anon.get(URL).json()['blocks']
        token = str(RefreshToken.for_user(self.owner).access_token)
        response = self.anon.get(URL, HTTP_AUTHORIZATION=f'Bearer {token}', HTTP_X_CONTEXT=f'ORGANIZATION:{self.org.pk}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['blocks'], anonymous)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertNotIn('public', response['Cache-Control'])
        garbage = self.anon.get(URL, HTTP_X_CONTEXT='nimporte-quoi')
        self.assertEqual(garbage.status_code, 200)

    def test_perf1b_forwarded_host_does_not_change_urls_nor_cache(self):
        self.make_offer()
        response = self.anon.get(URL, HTTP_X_FORWARDED_HOST='evil.example')
        text = response.content.decode()
        self.assertNotIn('evil.example', text)
        self.assertIn('http://testserver/', text)


class Perf1bCacheRecetteTests(HomeBase):
    def test_perf1b_second_call_is_served_from_cache_without_any_loader(self):
        self.make_offer()
        spies = {name: mock.Mock(wraps=loader) for name, loader in services.LOADERS.items()}
        with mock.patch.dict(services.LOADERS, spies):
            first = self.anon.get(URL).json()
            second = self.anon.get(URL).json()
        self.assertEqual(first, second)
        for name, spy in spies.items():
            self.assertEqual(spy.call_count, 1, name)

    def test_perf1b_event_cancelled_through_the_api_leaves_the_home_at_once(self):
        kept, cancelled = self.create_event(), self.create_event()
        self.assertEqual(self.anon.get(URL).json()['blocks']['events']['count'], 2)
        client, _ = self.organizer()
        response = client.post(reverse('events-cancel', args=[cancelled.pk]), {'message': 'Annulé.'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        dispatch_outbox_now()
        ids = [e['id'] for e in self.anon.get(URL).json()['blocks']['events']['results']]
        self.assertEqual(ids, [str(kept.pk)])

    def home_events(self):
        return self.anon.get(URL).json()['blocks']['events']['results']

    def test_event_moved_to_the_trash_through_the_api_leaves_the_home_at_once(self):
        kept, trashed = self.create_event(), self.create_event()
        self.assertEqual(len(self.home_events()), 2)
        client, _ = self.organizer()
        response = client.post(reverse('events-trash', args=[trashed.pk]))
        self.assertEqual(response.status_code, 200, response.content)
        dispatch_outbox_now()
        self.assertEqual([e['id'] for e in self.home_events()], [str(kept.pk)])
        published = OutboxEvent.objects.get(event_type='events.event_unlisted')
        self.assertEqual(published.payload, {'event_id': str(trashed.pk), 'reason': 'trashed'})
        replay = client.post(reverse('events-trash', args=[trashed.pk]))  # rejeu : aucun second événement
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(OutboxEvent.objects.filter(event_type='events.event_unlisted').count(), 1)

    def test_refused_trash_publishes_nothing_and_keeps_the_home(self):
        event = self.create_event()
        self.home_events()
        response = self.anon.post(reverse('events-trash', args=[event.pk]))
        self.assertEqual(response.status_code, 401, response.content)
        self.assertFalse(OutboxEvent.objects.filter(event_type='events.event_unlisted').exists())
        self.assertIsNotNone(cached('events'))

    def test_trashed_draft_publishes_nothing(self):
        draft = self.create_event(published=False)
        client, _ = self.organizer()
        response = client.post(reverse('events-trash', args=[draft.pk]))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(OutboxEvent.objects.filter(event_type='events.event_unlisted').exists())

    def test_changed_or_removed_photo_of_a_published_event_reaches_the_home_at_once(self):
        event = self.create_event()
        client, _ = self.organizer()
        for photo in (make_test_image(), ''):
            before = self.home_events()[0]['image']
            response = client.patch(reverse('events-manage-detail', args=[event.pk]), {'image': photo},
                                    format='multipart')
            self.assertEqual(response.status_code, 200, response.content)
            dispatch_outbox_now()
            self.assertNotEqual(self.home_events()[0]['image'], before)

    def test_photo_events_are_not_published_without_a_visible_change(self):
        draft, published = self.create_event(published=False), self.create_event()
        client, _ = self.organizer()
        changes = (
            (draft, {'image': make_test_image()}),  # affiche d'un brouillon
            (published, {'title': 'Nouveau titre'}),  # modification sans image
            (published, {'image': ''}),  # retrait alors qu'il n'y avait pas d'affiche
        )
        for event, data in changes:
            response = client.patch(reverse('events-manage-detail', args=[event.pk]), data, format='multipart')
            self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(OutboxEvent.objects.filter(event_type='events.event_photo_changed').exists())

    def test_perf1b_event_postponed_through_the_api_shows_new_dates(self):
        event = self.create_event()
        before = self.anon.get(URL).json()['blocks']['events']['results'][0]
        start = timezone.now() + timedelta(days=40)
        client, _ = self.organizer()
        response = client.post(reverse('events-postpone', args=[event.pk]), {
            'starts_at': start.isoformat(), 'ends_at': (start + timedelta(hours=2)).isoformat(),
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        dispatch_outbox_now()
        after = self.anon.get(URL).json()['blocks']['events']['results'][0]
        self.assertNotEqual(after['starts_at'], before['starts_at'])
        self.assertEqual(after['status'], 'POSTPONED')

    def test_perf1b_organization_lifecycle_and_restriction_events_invalidate_content(self):
        for event_type in ('identity.organization_lifecycle_changed', 'identity.organization_restriction_changed'):
            self.reset_cache()
            self.make_offer(title=f'Offre {event_type[-20:]}')
            self.anon.get(URL)
            for block in services.BLOCKS:
                self.assertIsNotNone(cached(block), (event_type, block))
            with transaction.atomic():
                publish_event(event_type, aggregate_type='organization', aggregate_id=self.org.pk,
                              payload={'organization_id': str(self.org.pk)})
            dispatch_outbox_now()
            for block in CONTENT_BLOCKS:
                self.assertIsNone(cached(block), (event_type, block))
            for block in ('categories', 'cities'):
                self.assertIsNotNone(cached(block), (event_type, block))

    def test_perf1b_removal_without_domain_event_is_bounded_by_ttl(self):
        """Masquage par la modération : aucun événement de domaine (plan §6), donc pas d'invalidation immédiate.
        Le retrait doit toutefois être visible au plus tard après `HOME_CACHE_TTL + HOME_CACHE_JITTER` secondes."""
        kept = self.make_offer(title='Offre gardée')
        hidden = self.make_offer(title='Offre sanctionnée')
        self.anon.get(URL)
        marketplace_services.hide_by_moderation(hidden.pk)
        self.assertFalse(Offer.objects.get(pk=hidden.pk).is_active)
        later = time.time() + services.HOME_CACHE_TTL + services.HOME_CACHE_JITTER + 1
        with mock.patch('django.core.cache.backends.locmem.time.time', return_value=later):
            ids = {p['id'] for p in self.anon.get(URL).json()['blocks']['posts']['results']}
        self.assertEqual(ids, {str(kept.pk)})


class Perf1bThrottleAndSchemaRecetteTests(HomeBase):
    def test_perf1b_token_does_not_bypass_the_home_limit_and_429_is_json(self):
        token = str(RefreshToken.for_user(self.buyer).access_token)
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'home': '1/hour'}):
            first = self.anon.get(URL, REMOTE_ADDR='10.9.9.1')
            second = self.anon.get(URL, REMOTE_ADDR='10.9.9.1', HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual((first.status_code, second.status_code), (200, 429))
        self.assertEqual(second.json()['code'], 'throttled')
        self.assertTrue(second['Retry-After'])
        self.assertNotIn('public', second.get('Cache-Control', ''))

    def test_perf1b_openapi_documents_the_home_endpoint(self):
        schema = SchemaGenerator().get_schema(request=None, public=True)
        self.assertIn('/api/v1/home/', schema['paths'])
        item = schema['paths']['/api/v1/home/']
        self.assertEqual(set(item) & {'get', 'post', 'put', 'patch', 'delete'}, {'get'})
        operation = item['get']
        self.assertIn('blocks', [p.get('name') for p in operation['parameters'] if p.get('in') == 'query'])
        ref = operation['responses']['200']['content']['application/json']['schema']['$ref']
        component = schema['components']['schemas'][ref.rsplit('/', 1)[-1]]
        self.assertEqual(set(component['properties']), {'generated_at', 'blocks'})
        self.assertEqual(operation.get('security'), [{}])  # lecture publique, sans authentification

"""L2-10 : diffusion sociale (fournisseur factice) : connexion, file, envoi avec reprise, droits, confidentialité."""
import uuid
from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.identity.models import Membership, Organization, User
from apps.jobs.models import JobOffer
from apps.moderation.models import AuditLog
from apps.platform_core.registry import EventData
from apps.platform_core.testing import dispatch_outbox_now

from . import content, crypto, services, subscribers
from .models import SocialConnection, SocialPost, SocialSettings
from .providers import FakeSocialProvider

TOKEN = 'EAAB-secret-token-123456'


class Base(APITestCase):
    def setUp(self):
        cache.clear()
        FakeSocialProvider.sent = []
        FakeSocialProvider.fail_with = None
        self.addCleanup(setattr, FakeSocialProvider, 'fail_with', None)
        self.org = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
        self.owner = self.member('owner@example.com', 'OWNER')
        self.editor = self.member('editor@example.com', 'EDITOR')
        self.stranger = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre')
        self.url = reverse('social-connection', args=[self.org.pk])

    def member(self, email, role):
        user = User.objects.create_user(email=email, password='x', full_name=role.title())
        Membership.objects.create(organization=self.org, user=user, role=role)
        return user

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def connect(self, **extra):
        body = {'page_id': '1234567890', 'page_name': 'Atelier X', 'access_token': TOKEN, **extra}
        return self.client_for(self.owner).put(self.url, body, format='json')

    def offer(self):
        return JobOffer.objects.create(
            organization_id=self.org.pk, title='Menuisier confirmé', contract_type='CDI', description='Meubles. Tel 0812345678',
            deadline=timezone.now() + timedelta(days=10), published_at=timezone.now(), salary_text='900 USD')


class ConnectionApiTests(Base):
    def test_connect_never_returns_the_token_and_stores_it_encrypted(self):
        response = self.connect()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn(TOKEN, response.content.decode())
        self.assertNotIn('token', ' '.join(response.json().keys()))
        self.assertTrue(response.json()['connected'])
        stored = SocialConnection.objects.get().token_encrypted
        self.assertNotIn(TOKEN, stored)
        self.assertEqual(crypto.decrypt(stored), TOKEN)
        self.assertNotIn(TOKEN, self.client_for(self.owner).get(self.url).content.decode())
        self.assertTrue(AuditLog.objects.filter(action='SOCIAL_CONNECTED').exists())

    def test_editor_and_stranger_are_denied(self):
        for user in (self.editor, self.stranger):
            response = self.client_for(user).put(
                self.url, {'page_id': '1', 'page_name': 'X', 'access_token': TOKEN}, format='json')
            self.assertEqual(response.status_code, 403, user)
            self.assertEqual(self.client_for(user).get(self.url).status_code, 403)
        self.assertFalse(SocialConnection.objects.exists())
        self.assertEqual(APIClient().get(self.url).status_code, 401)

    def test_invalid_input(self):
        client = self.client_for(self.owner)
        self.assertEqual(client.put(self.url, {'page_id': '12 34', 'page_name': 'X', 'access_token': TOKEN},
                                    format='json').status_code, 400)
        self.assertEqual(client.put(self.url, {'page_id': '1', 'page_name': 'X', 'access_token': 'court'},
                                    format='json').status_code, 400)

    def test_page_id_refuses_dot_only_values(self):
        client = self.client_for(self.owner)
        for bad in ('..', '.', '-', '...'):
            response = client.put(self.url, {'page_id': bad, 'page_name': 'X', 'access_token': TOKEN}, format='json')
            self.assertEqual(response.status_code, 400, bad)
        self.assertFalse(SocialConnection.objects.exists())

    def test_dedicated_key_encrypts_and_legacy_tokens_stay_readable(self):
        legacy = crypto.encrypt(TOKEN)  # sans clé dédiée : dérivée de SECRET_KEY
        with override_settings(SOCIAL_TOKEN_KEY='cle-dediee-de-test'):
            self.assertEqual(crypto.decrypt(legacy), TOKEN)
            fresh = crypto.encrypt(TOKEN)
            self.assertEqual(crypto.decrypt(fresh), TOKEN)
        self.assertEqual(crypto.decrypt(fresh), '')  # sans la clé dédiée, illisible

    def test_state_before_connection_and_options(self):
        body = self.client_for(self.owner).get(self.url).json()
        self.assertFalse(body['connected'])
        self.connect()
        response = self.client_for(self.owner).patch(self.url, {'publish_jobs': False}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['options']['publish_jobs'])
        self.assertTrue(AuditLog.objects.filter(action='SOCIAL_OPTIONS_CHANGED').exists())

    def test_disconnect_erases_token_and_is_audited(self):
        self.connect()
        self.assertEqual(self.client_for(self.owner).delete(self.url).status_code, 204)
        connection = SocialConnection.objects.get()
        self.assertEqual((connection.status, connection.token_encrypted), (SocialConnection.DISCONNECTED, ''))
        self.assertTrue(AuditLog.objects.filter(action='SOCIAL_DISCONNECTED').exists())
        self.assertEqual(self.client_for(self.owner).delete(self.url).status_code, 404)


class PublishingTests(Base):
    def published_post(self):
        self.connect()
        offer = self.offer()
        services.on_content_published('JOB', offer.pk, self.org.pk)
        return offer, SocialPost.objects.get()

    def test_outbox_job_publication_queues_then_command_sends_once(self):
        self.connect()
        offer = self.offer()
        from django.db import transaction
        from apps.platform_core.services import publish_event
        with transaction.atomic():
            publish_event('jobs.offer_published', aggregate_type='job_offer', aggregate_id=offer.pk,
                          payload={'offer_id': str(offer.pk), 'organization_id': str(self.org.pk)})
        dispatch_outbox_now()
        post = SocialPost.objects.get()
        self.assertEqual(post.status, SocialPost.PENDING)
        out = StringIO()
        call_command('publish_social_posts', stdout=out)
        call_command('publish_social_posts', stdout=out)  # idempotent
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.SENT)
        self.assertEqual(len(FakeSocialProvider.sent), 1)
        self.assertIn(f'/jobs/{offer.pk}', post.message)
        self.assertTrue(post.external_id)

    def test_message_has_no_private_data(self):
        offer, _ = self.published_post()
        call_command('publish_social_posts', stdout=StringIO())
        message = SocialPost.objects.get().message
        for private in ('0812345678', '900', 'USD', 'owner@example.com'):
            self.assertNotIn(private, message)
        self.assertIn('Menuisier confirmé', message)

    def test_sponsored_label(self):
        message, _ = content.build('JOB', self.offer().pk, sponsored=True)
        self.assertTrue(message.startswith('Sponsorisé'))
        self.assertFalse(content.build('JOB', self.offer().pk)[0].startswith('Sponsorisé'))

    def test_option_off_or_no_page_queues_nothing(self):
        self.assertFalse(services.on_content_published('JOB', uuid.uuid4(), self.org.pk))
        self.connect(publish_jobs=False)
        self.assertFalse(services.on_content_published('JOB', uuid.uuid4(), self.org.pk))
        self.assertFalse(SocialPost.objects.exists())

    def test_duplicate_event_creates_one_post(self):
        self.connect()
        offer_id = uuid.uuid4()
        self.assertTrue(services.on_content_published('JOB', offer_id, self.org.pk))
        self.assertFalse(services.on_content_published('JOB', offer_id, self.org.pk))
        self.assertEqual(SocialPost.objects.count(), 1)

    def test_failure_is_retried_until_cap_then_manual_retry(self):
        _, post = self.published_post()
        FakeSocialProvider.fail_with = "Page injoignable"
        config = SocialSettings.get_solo()
        later = timezone.now()
        for _ in range(config.max_attempts + 2):
            later += timedelta(minutes=config.retry_delay_minutes + 1)
            services.publish_pending(now=later)
        post.refresh_from_db()
        self.assertEqual((post.status, post.attempts), (SocialPost.FAILED, config.max_attempts))
        self.assertEqual(post.last_error, "Page injoignable")
        FakeSocialProvider.fail_with = None
        response = self.client_for(self.owner).post(reverse('social-post-retry', args=[self.org.pk, post.pk]))
        self.assertEqual(response.status_code, 200, response.content)
        services.publish_pending(now=later + timedelta(hours=1))
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.SENT)

    def test_retry_only_failed_and_only_by_authorized(self):
        _, post = self.published_post()
        url = reverse('social-post-retry', args=[self.org.pk, post.pk])
        self.assertEqual(self.client_for(self.owner).post(url).status_code, 409)
        self.assertEqual(self.client_for(self.editor).post(url).status_code, 403)

    def test_failed_attempt_waits_for_delay(self):
        _, post = self.published_post()
        FakeSocialProvider.fail_with = "Erreur"
        services.publish_pending()
        FakeSocialProvider.fail_with = None
        services.publish_pending()  # trop tôt : délai non écoulé
        post.refresh_from_db()
        self.assertEqual((post.status, post.attempts), (SocialPost.FAILED, 1))

    def test_overlapping_executions_publish_only_once(self):
        """Une seconde exécution du cron lancée pendant l'appel réseau de la première ne republie pas."""
        _, post = self.published_post()
        inner = {}

        class Reentrant(FakeSocialProvider):
            def publish(provider, **kwargs):
                inner['counts'] = services.publish_pending(provider=FakeSocialProvider())
                return super().publish(**kwargs)

        counts = services.publish_pending(provider=Reentrant())
        post.refresh_from_db()
        self.assertEqual(inner['counts'], {'sent': 0, 'failed': 0, 'skipped': 0})  # rien d'éligible pendant l'envoi
        self.assertEqual(counts['sent'], 1)
        self.assertEqual(len(FakeSocialProvider.sent), 1)
        self.assertEqual((post.status, post.attempts, post.claim_token), (SocialPost.SENT, 1, ''))

    def test_lost_claim_is_skipped_and_stale_sending_is_resumed(self):
        _, post = self.published_post()
        config = SocialSettings.get_solo()
        now = timezone.now()
        token = services._claim(post.pk, now, config)
        self.assertTrue(token)
        self.assertIsNone(services._claim(post.pk, now, config))  # déjà prise
        self.assertEqual(services.publish_pending(now=now)['sent'], 0)
        self.assertEqual(FakeSocialProvider.sent, [])
        later = now + timedelta(minutes=config.sending_timeout_minutes + 1)
        self.assertEqual(services.publish_pending(now=later)['sent'], 1)  # exécution interrompue : reprise
        post.refresh_from_db()
        self.assertEqual((post.status, post.attempts), (SocialPost.SENT, 2))

    def test_unavailable_content_fails_without_retry(self):
        self.connect()
        services.on_content_published('JOB', uuid.uuid4(), self.org.pk)
        services.publish_pending()
        post = SocialPost.objects.get()
        self.assertEqual(post.status, SocialPost.FAILED)
        self.assertEqual(post.attempts, SocialSettings.get_solo().max_attempts)

    def test_disconnect_cancels_pending(self):
        _, post = self.published_post()
        self.client_for(self.owner).delete(self.url)
        post.refresh_from_db()
        self.assertEqual(post.status, SocialPost.FAILED)
        self.assertEqual(services.publish_pending()['sent'], 0)

    def test_posts_list_is_paginated_filtered_and_protected(self):
        self.published_post()
        url = reverse('social-posts', args=[self.org.pk])
        body = self.client_for(self.owner).get(url).json()
        self.assertEqual(body['count'], 1)
        self.assertEqual(body['results'][0]['status'], 'PENDING')
        self.assertEqual(self.client_for(self.owner).get(url, {'status': 'SENT'}).json()['count'], 0)
        self.assertEqual(self.client_for(self.owner).get(url, {'status': 'X'}).status_code, 400)
        self.assertEqual(self.client_for(self.stranger).get(url).status_code, 403)
        self.assertNotIn(TOKEN, self.client_for(self.owner).get(url).content.decode())

    def test_event_and_campaign_subscribers_queue_posts(self):
        self.connect()
        now = timezone.now()
        ev = lambda t, p: EventData(id=uuid.uuid4(), event_type=t, version=1, payload=p, created_at=now)  # noqa: E731
        subscribers.queue_event_post(ev('events.event_published', {
            'event_id': str(uuid.uuid4()), 'organizer_context_type': 'ORGANIZATION', 'organizer_context_id': str(self.org.pk)}))
        subscribers.queue_event_post(ev('events.event_published', {  # contexte personnel : ignoré
            'event_id': str(uuid.uuid4()), 'organizer_context_type': 'USER', 'organizer_context_id': str(self.org.pk)}))
        subscribers.queue_campaign_post(ev('campaigns.campaign_published', {
            'campaign_id': str(uuid.uuid4()), 'organization_id': str(self.org.pk)}))
        self.assertEqual(sorted(SocialPost.objects.values_list('content_type', flat=True)), ['CAMPAIGN', 'EVENT'])

    @override_settings(SOCIAL_PROVIDER='fake')
    def test_default_provider_is_fake(self):
        from .providers import get_provider
        self.assertIsInstance(get_provider(), FakeSocialProvider)

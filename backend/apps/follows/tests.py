"""DEMO-A : page publique d'organisation, suivi (abonnés), fil de publications et notification groupée."""
from datetime import timedelta

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.common.factories import make_test_image
from apps.identity.models import Membership, Organization, ProviderProfile, User
from apps.identity.testing import make_archived, make_suspended
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core.models import OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from .models import Follow, FollowSettings, Post

PAGE_KEYS = {
    'context_type', 'context_id', 'display_name', 'photo', 'cover', 'description', 'org_type', 'city_id',
    'commune_id', 'category_ids', 'verified_claims', 'verification_summary', 'member_since', 'followers_count',
    'active_offers_count', 'posts_count', 'seller_rating',
}
SENTINEL_PHONE = '+243899887766'
SENTINEL_EMAIL = 'sentinelle-privee@example.com'
SENTINEL_NIF = 'NIF-SENTINELLE-777'
SENTINEL_NAME = 'Zorglub'


def page_url(org_id):
    return reverse('organization_page', args=[org_id])


def posts_url(org_id):
    return reverse('organization_posts', args=[org_id])


def follow_url(kind, target_id):
    return reverse('follow_target', args=[kind, target_id])


class Base(APITestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user(
            email=SENTINEL_EMAIL, password='x', full_name=f'Marie {SENTINEL_NAME} Kabongo', phone=SENTINEL_PHONE,
        )
        self.org = Organization.objects.create(
            name='Atelier X', org_type='ENTREPRISE', description='Menuiserie à Kinshasa.', nif=SENTINEL_NIF,
        )
        Membership.objects.create(organization=self.org, user=self.owner, role='OWNER')
        self.editor = self.member('editor@example.com', 'EDITOR')
        self.analyst = self.member('analyst@example.com', 'ANALYST')
        self.fan = User.objects.create_user(email='fan@example.com', password='x', full_name='Fan Un')
        self.fan2 = User.objects.create_user(email='fan2@example.com', password='x', full_name='Fan Deux')
        self.anon = APIClient()

    def member(self, email, role):
        user = User.objects.create_user(email=email, password='x', full_name=role.title())
        Membership.objects.create(organization=self.org, user=user, role=role)
        return user

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client


class PageTests(Base):
    def test_public_page_whitelist_and_no_private_data(self):
        response = self.anon.get(page_url(self.org.pk))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(set(response.json()), PAGE_KEYS)
        body = response.content.decode()
        for forbidden in (SENTINEL_PHONE, SENTINEL_EMAIL, SENTINEL_NIF, SENTINEL_NAME):
            self.assertNotIn(forbidden, body)
        data = response.json()
        self.assertEqual(data['display_name'], 'Atelier X')
        self.assertEqual(data['org_type'], 'ENTREPRISE')
        self.assertIsNone(data['cover'])
        self.assertEqual(data['seller_rating'], {'average': None, 'count': 0})
        self.assertEqual((data['followers_count'], data['posts_count'], data['active_offers_count']), (0, 0, 0))

    def test_followers_count_is_correct(self):
        self.as_user(self.fan).put(follow_url('organization', self.org.pk))
        self.as_user(self.fan2).put(follow_url('organization', self.org.pk))
        self.assertEqual(self.anon.get(page_url(self.org.pk)).json()['followers_count'], 2)
        self.as_user(self.fan).delete(follow_url('organization', self.org.pk))
        self.assertEqual(self.anon.get(page_url(self.org.pk)).json()['followers_count'], 1)

    def test_neutral_404_for_unknown_suspended_archived(self):
        unknown = self.anon.get(page_url('00000000-0000-4000-8000-000000000001'))
        self.assertEqual((unknown.status_code, unknown.json()['code']), (404, 'not_found'))
        make_suspended(self.org)
        suspended = self.anon.get(page_url(self.org.pk))
        self.assertEqual(suspended.status_code, 404)
        self.assertEqual(suspended.json(), unknown.json())  # aucun oracle d'existence
        self.assertEqual(self.anon.get(posts_url(self.org.pk)).status_code, 404)

    def test_archived_and_hidden_are_404(self):
        make_archived(self.org)
        self.assertEqual(self.anon.get(page_url(self.org.pk)).status_code, 404)
        other = Organization.objects.create(name='Cachée', org_type='ENTREPRISE', public_visibility_blocked=True)
        Membership.objects.create(organization=other, user=self.owner, role='OWNER')
        self.assertEqual(self.anon.get(page_url(other.pk)).status_code, 404)

    def test_expired_token_does_not_break_public_page(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer invalide')
        self.assertEqual(client.get(page_url(self.org.pk)).status_code, 200)

    def test_page_query_count_is_constant(self):
        self.anon.get(page_url(self.org.pk))
        with CaptureQueriesContext(connection) as small:
            self.anon.get(page_url(self.org.pk))
        for i in range(5):
            user = User.objects.create_user(email=f'f{i}@example.com', password='x', full_name='F')
            Follow.objects.create(user_id=user.pk, context_type='ORGANIZATION', context_id=self.org.pk)
            Post.objects.create(context_type='ORGANIZATION', context_id=self.org.pk, body='Texte de test long')
        with CaptureQueriesContext(connection) as big:
            self.anon.get(page_url(self.org.pk))
        self.assertEqual(len(small), len(big))


class FollowTests(Base):
    def test_requires_authentication(self):
        for method in ('get', 'put', 'delete', 'patch'):
            response = getattr(self.anon, method)(follow_url('organization', self.org.pk))
            self.assertEqual(response.status_code, 401, method)
        self.assertEqual(self.anon.get(reverse('follow_list')).status_code, 401)

    def test_follow_is_idempotent(self):
        client = self.as_user(self.fan)
        first = client.put(follow_url('organization', self.org.pk))
        second = client.put(follow_url('organization', self.org.pk))
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.json(), {'following': True, 'notify_posts': True, 'followers_count': 1})
        self.assertEqual(second.json(), first.json())
        self.assertEqual(Follow.objects.count(), 1)

    def test_unfollow_is_idempotent(self):
        client = self.as_user(self.fan)
        client.put(follow_url('organization', self.org.pk))
        first = client.delete(follow_url('organization', self.org.pk))
        second = client.delete(follow_url('organization', self.org.pk))
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(second.json(), {'following': False, 'followers_count': 0})
        self.assertEqual(Follow.objects.count(), 0)

    def test_cannot_follow_own_organization(self):
        for user in (self.owner, self.editor, self.analyst):
            response = self.as_user(user).put(follow_url('organization', self.org.pk))
            self.assertEqual((response.status_code, response.json()['code']), (400, 'cannot_follow_own_context'))
        self.assertEqual(Follow.objects.count(), 0)
        state = self.as_user(self.owner).get(follow_url('organization', self.org.pk)).json()
        self.assertTrue(state['is_own_context'])

    def test_follow_hidden_target_is_neutral_404(self):
        make_suspended(self.org)
        response = self.as_user(self.fan).put(follow_url('organization', self.org.pk))
        self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        self.assertEqual(self.as_user(self.fan).put(follow_url('organization', 'pas-un-uuid')).status_code, 404)
        self.assertEqual(self.as_user(self.fan).put(follow_url('user', self.owner.pk)).status_code, 404)

    def test_follow_provider(self):
        from apps.marketplace.models import Offer
        from apps.catalog.models import Category, City, Commune
        provider = ProviderProfile.objects.create(user=self.owner, display_name='Marie couture', bio='Couture')
        client = self.as_user(self.fan)
        # Sans offre publique : pas de page, donc pas de suivi (règle 10).
        self.assertEqual(client.put(follow_url('provider', provider.pk)).status_code, 404)
        city = City.objects.create(name='Kinshasa')
        Offer.objects.create(
            seller_context_type='PROVIDER', seller_context_id=provider.pk, created_by=self.owner,
            category_id=Category.objects.create(name='Mode', slug='mode').id,
            commune_id=Commune.objects.create(city=city, name='Gombe').id,
            title='Robe sur mesure', description='Description suffisamment longue.', price=10,
            main_image=make_test_image(),
        )
        response = client.put(follow_url('provider', provider.pk))
        self.assertEqual(response.status_code, 200, response.content)
        own = self.as_user(self.owner).put(follow_url('provider', provider.pk))
        self.assertEqual((own.status_code, own.json()['code']), (400, 'cannot_follow_own_context'))

    def test_follow_limit(self):
        FollowSettings.objects.update_or_create(pk=FollowSettings.SINGLETON_ID, defaults={'max_follows_per_account': 1})
        other = Organization.objects.create(name='Autre', org_type='ENTREPRISE')
        Membership.objects.create(organization=other, user=self.owner, role='OWNER')
        client = self.as_user(self.fan)
        self.assertEqual(client.put(follow_url('organization', self.org.pk)).status_code, 200)
        response = client.put(follow_url('organization', other.pk))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'follow_limit_reached'))
        # Idempotence préservée à la limite.
        self.assertEqual(client.put(follow_url('organization', self.org.pk)).status_code, 200)

    def test_state_and_preferences(self):
        client = self.as_user(self.fan)
        url = follow_url('organization', self.org.pk)
        self.assertEqual(client.get(url).json(), {'following': False, 'notify_posts': False, 'is_own_context': False})
        missing = client.patch(url, {'notify_posts': False}, format='json')
        self.assertEqual((missing.status_code, missing.json()['code']), (404, 'not_following'))
        client.put(url)
        response = client.patch(url, {'notify_posts': False}, format='json')
        self.assertEqual((response.status_code, response.json()), (200, {'following': True, 'notify_posts': False}))
        self.assertEqual(client.get(url).json()['notify_posts'], False)
        self.assertEqual(client.patch(url, {}, format='json').status_code, 400)
        self.assertEqual(client.patch(url, {'notify_posts': 'peut-être'}, format='json').status_code, 400)

    def test_my_follows_paginated_and_availability(self):
        other = Organization.objects.create(name='Autre', org_type='BOUTIQUE')
        Membership.objects.create(organization=other, user=self.owner, role='OWNER')
        client = self.as_user(self.fan)
        client.put(follow_url('organization', self.org.pk))
        client.put(follow_url('organization', other.pk))
        data = client.get(reverse('follow_list')).json()
        self.assertEqual(set(data), {'count', 'next', 'previous', 'results'})
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['results'][0]['display_name'], 'Autre')  # le plus récent d'abord
        self.assertEqual(set(data['results'][0]), {
            'context_type', 'context_id', 'display_name', 'photo', 'org_type', 'notify_posts', 'followed_at',
            'is_available',
        })
        make_suspended(other)
        rows = {r['context_id']: r for r in client.get(reverse('follow_list')).json()['results']}
        hidden = rows[str(other.pk)]
        self.assertEqual((hidden['is_available'], hidden['display_name'], hidden['org_type']), (False, None, None))
        self.assertTrue(rows[str(self.org.pk)]['is_available'])
        self.assertEqual(client.get(reverse('follow_list'), {'page_size': 1}).json()['count'], 2)
        self.assertEqual(client.get(reverse('follow_list'), {'type': 'provider'}).json()['count'], 0)
        self.assertEqual(client.get(reverse('follow_list'), {'type': 'x'}).status_code, 400)

    def test_my_follows_are_private_to_each_user(self):
        self.as_user(self.fan).put(follow_url('organization', self.org.pk))
        self.assertEqual(self.as_user(self.fan2).get(reverse('follow_list')).json()['count'], 0)


class PostTests(Base):
    def publish(self, user, body='Nouvelle collection disponible !', **extra):
        return self.as_user(user).post(posts_url(self.org.pk), {'body': body, **extra}, format='multipart')

    def test_roles_that_can_publish(self):
        for user in (self.owner, self.editor):
            self.assertEqual(self.publish(user).status_code, 201, user.email)
        for user in (self.analyst, self.fan):
            response = self.publish(user)
            self.assertEqual(response.status_code, 403, user.email)
        self.assertEqual(self.publish(self.analyst).json()['code'], 'DENY_PERMISSION')
        self.assertEqual(self.publish(self.fan).json()['code'], 'DENY_RELATION')
        self.assertEqual(self.anon.post(posts_url(self.org.pk), {'body': 'x' * 20}).status_code, 401)

    def test_publish_response_audit_and_list(self):
        response = self.publish(self.editor, image=make_test_image())
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual(set(data), {'id', 'body', 'image', 'created_at'})
        self.assertTrue(data['image'].endswith('.webp'))
        self.assertTrue(AuditLog.objects.filter(action='ORG_POST_CREATED', actor=self.editor).exists())
        listing = self.anon.get(posts_url(self.org.pk)).json()
        self.assertEqual((listing['count'], listing['results'][0]['id']), (1, data['id']))
        self.assertEqual(self.anon.get(page_url(self.org.pk)).json()['posts_count'], 1)

    def test_invalid_body(self):
        self.assertEqual(self.publish(self.owner, body='').status_code, 400)
        self.assertEqual(self.publish(self.owner, body='   ').status_code, 400)
        self.assertEqual(self.publish(self.owner, body='x' * 1001).status_code, 400)
        self.assertEqual(self.as_user(self.owner).post(posts_url(self.org.pk), {}, format='json').status_code, 400)
        bad = self.as_user(self.owner).post(
            posts_url(self.org.pk), {'body': 'Texte valide', 'image': make_test_image('a.txt')}, format='multipart',
        )
        self.assertIn(bad.status_code, (400,))
        self.assertEqual(Post.objects.count(), 0)

    def test_daily_limit_from_settings(self):
        FollowSettings.objects.update_or_create(pk=FollowSettings.SINGLETON_ID, defaults={'max_posts_per_day': 2})
        self.assertEqual(self.publish(self.owner).status_code, 201)
        self.assertEqual(self.publish(self.owner).status_code, 201)
        response = self.publish(self.owner)
        self.assertEqual((response.status_code, response.json()['code']), (429, 'post_limit_reached'))

    def test_suspended_and_archived_organization_cannot_publish(self):
        make_suspended(self.org)
        self.assertEqual(self.publish(self.owner).json()['code'], 'DENY_SECURITY')

    def test_archived_organization_cannot_publish(self):
        make_archived(self.org)
        self.assertEqual(self.publish(self.owner).json()['code'], 'DENY_OBJECT_STATE')

    def test_delete_post(self):
        post_id = self.publish(self.owner).json()['id']
        url = reverse('organization_post_detail', args=[self.org.pk, post_id])
        self.assertEqual(self.as_user(self.analyst).delete(url).status_code, 403)
        self.assertEqual(self.as_user(self.fan).delete(url).status_code, 403)
        self.assertEqual(self.anon.delete(url).status_code, 401)
        self.assertEqual(self.as_user(self.editor).delete(url).status_code, 204)
        self.assertEqual(Post.objects.count(), 0)
        again = self.as_user(self.editor).delete(url)
        self.assertEqual((again.status_code, again.json()['code']), (404, 'post_not_found'))
        self.assertTrue(AuditLog.objects.filter(action='ORG_POST_DELETED').exists())

    def test_cannot_delete_post_of_another_organization(self):
        other = Organization.objects.create(name='Autre', org_type='ENTREPRISE')
        Membership.objects.create(organization=other, user=self.fan, role='OWNER')
        post_id = self.publish(self.owner).json()['id']
        url = reverse('organization_post_detail', args=[other.pk, post_id])
        self.assertEqual(self.as_user(self.fan).delete(url).status_code, 404)
        self.assertEqual(Post.objects.count(), 1)

    def test_list_is_paginated_newest_first(self):
        for i in range(3):
            post = Post.objects.create(context_type='ORGANIZATION', context_id=self.org.pk, body=f'Publication {i} longue')
            Post.objects.filter(pk=post.pk).update(created_at=timezone.now() + timedelta(minutes=i))
        data = self.anon.get(posts_url(self.org.pk), {'page_size': 2}).json()
        self.assertEqual((data['count'], len(data['results'])), (3, 2))
        self.assertIsNotNone(data['next'])
        self.assertEqual(data['results'][0]['body'], 'Publication 2 longue')


class NotificationTests(Base):
    def setUp(self):
        super().setUp()
        for user in (self.fan, self.fan2):
            self.as_user(user).put(follow_url('organization', self.org.pk))

    def publish(self, body='Texte secret de la publication'):
        response = self.as_user(self.owner).post(posts_url(self.org.pk), {'body': body}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        dispatch_outbox_now()

    def notifications(self, user):
        return Notification.objects.filter(user=user, title='Nouvelle publication')

    def test_event_has_no_personal_data(self):
        self.publish()
        event = OutboxEvent.objects.get(event_type='follows.post_published')
        self.assertEqual(set(event.payload), {'context_type', 'context_id', 'post_id'})

    def test_followers_are_notified_once_per_window(self):
        self.publish()
        self.publish('Deuxième publication du jour')
        self.assertEqual(self.notifications(self.fan).count(), 1)
        self.assertEqual(self.notifications(self.fan2).count(), 1)
        note = self.notifications(self.fan).get()
        self.assertEqual(note.link, f'/seller/organization/{self.org.pk}')
        self.assertIn('Atelier X', note.content)
        for private in ('secret', SENTINEL_NAME, SENTINEL_PHONE, SENTINEL_EMAIL):
            self.assertNotIn(private, note.title + note.content + (note.link or ''))
        self.assertIsNone(note.context_type)  # notification personnelle de l'abonné

    def test_new_window_notifies_again(self):
        self.publish()
        Follow.objects.update(last_notified_at=timezone.now() - timedelta(hours=25))
        self.publish('Publication du lendemain')
        self.assertEqual(self.notifications(self.fan).count(), 2)

    def test_notify_preference_off_and_non_followers(self):
        self.as_user(self.fan).patch(follow_url('organization', self.org.pk), {'notify_posts': False}, format='json')
        stranger = User.objects.create_user(email='s@example.com', password='x', full_name='Passant')
        self.publish()
        self.assertEqual(self.notifications(self.fan).count(), 0)
        self.assertEqual(self.notifications(stranger).count(), 0)
        self.assertEqual(self.notifications(self.fan2).count(), 1)
        self.assertEqual(self.notifications(self.owner).count(), 0)

    def test_suspended_organization_notifies_nobody(self):
        response = self.as_user(self.owner).post(posts_url(self.org.pk), {'body': 'Texte de test'}, format='json')
        self.assertEqual(response.status_code, 201)
        make_suspended(self.org)
        dispatch_outbox_now()
        self.assertEqual(Notification.objects.filter(title='Nouvelle publication').count(), 0)


class PurgeTests(Base):
    def test_purge_follows_of_deleted_account_and_provider(self):
        from . import services
        self.as_user(self.fan).put(follow_url('organization', self.org.pk))
        self.assertEqual(services.purge_seller_context('USER', self.fan.pk), 1)
        self.assertEqual(Follow.objects.count(), 0)
        self.assertEqual(services.purge_seller_context('USER', self.fan.pk), 0)  # idempotent

"""PERF-1 : les listes publiques ne relisent plus tous les organisateurs ; réglages mémorisés par requête."""
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.common.models import REQUEST_SETTINGS_CACHE
from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization, User
from apps.payments import promotions_services
from apps.reviews.models import ReviewSettings

from . import services
from .tests import EventsBase


class PublicListsPerfTests(EventsBase):
    def make_org(self, name):
        owner = User.objects.create_user(email=f'{name}@example.com', password='x', full_name=name)
        org = Organization.objects.create(name=name, org_type='ENTREPRISE')
        Membership.objects.create(organization=org, user=owner, role='OWNER')
        return org

    def test_subquery_matches_flags_and_hides_blocked(self):
        hidden = self.make_org('Masquee')
        hidden.public_visibility_blocked = True
        hidden.save()
        ids = set(identity_services.public_organization_ids_queryset().values_list('id', flat=True))
        self.assertIn(self.org.pk, ids)
        self.assertNotIn(hidden.pk, ids)
        flags = identity_services.get_seller_context_public_flags(
            [('ORGANIZATION', self.org.pk), ('ORGANIZATION', hidden.pk)])
        self.assertEqual({o for (_, o), ok in flags.items() if ok}, {self.org.pk})

    def test_public_events_hide_blocked_organizer_with_constant_queries(self):
        self.create_event()
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(self.client.get(reverse('events-list')).status_code, 200)
            return len(ctx)

        base = count()
        for _ in range(3):
            self.create_event()
        self.assertLessEqual(count(), base)
        self.org.public_visibility_blocked = True
        self.org.save()
        self.assertEqual(services.public_queryset().count(), 0)

    def test_sponsored_organization_summaries_are_batched(self):
        orgs = [self.make_org(f'Org{i}') for i in range(4)]
        with CaptureQueriesContext(connection) as small:
            promotions_services._public_organization_summaries([orgs[0].pk])
        with CaptureQueriesContext(connection) as large:
            result = promotions_services._public_organization_summaries([o.pk for o in orgs])
        self.assertEqual(len(result), 4)
        self.assertLessEqual(len(large), len(small) + 1)
        orgs[0].public_visibility_blocked = True
        orgs[0].save()
        self.assertNotIn(orgs[0].pk, promotions_services._public_organization_summaries([o.pk for o in orgs]))


class RequestSettingsMemoTests(EventsBase):
    def test_singleton_read_once_per_request_scope_and_invalidated_on_save(self):
        ReviewSettings.get_solo()
        token = REQUEST_SETTINGS_CACHE.set({})
        try:
            with CaptureQueriesContext(connection) as ctx:
                first = ReviewSettings.get_solo()
                ReviewSettings.get_solo()
                ReviewSettings.get_solo()
            self.assertEqual(len(ctx), 1)
            first.min_reviews_to_display = 7
            first.save()
            self.assertEqual(ReviewSettings.get_solo().min_reviews_to_display, 7)
        finally:
            REQUEST_SETTINGS_CACHE.reset(token)

    def test_no_memo_outside_a_request(self):
        ReviewSettings.get_solo()
        with CaptureQueriesContext(connection) as ctx:
            ReviewSettings.get_solo()
            ReviewSettings.get_solo()
        self.assertEqual(len(ctx), 2)


class HttpCachingTests(EventsBase):
    URL = '/api/v1/marketplace/categories/'

    def test_reference_data_is_publicly_cacheable_for_anonymous_visitors(self):
        response = self.anon.get(self.URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn('max-age=60', response['Cache-Control'])
        self.assertIn('public', response['Cache-Control'])

    def test_reference_data_is_never_public_with_token_or_context(self):
        response = self.anon.get(self.URL, HTTP_AUTHORIZATION='Bearer invalide')
        self.assertNotIn('public', response.get('Cache-Control', ''))
        response = self.anon.get(self.URL, HTTP_X_CONTEXT='USER:x')
        self.assertIn('no-store', response['Cache-Control'])

    def test_etag_gives_304_when_unchanged(self):
        first = self.anon.get(self.URL)
        etag = first['ETag']
        second = self.anon.get(self.URL, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(second.status_code, 304)

    def test_public_event_list_is_not_publicly_cacheable(self):
        self.assertNotIn('public', self.anon.get('/api/v1/events/').get('Cache-Control', ''))

"""L1-10 : consentement, positions arrondies, filtre « près de moi », provenance avec seuil."""
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status

from apps.identity.models import Membership, Organization, User
from apps.marketplace.tests import MarketplaceTestBase
from apps.moderation.models import AuditLog

from . import services
from .models import GeoPoint, GeoSettings, ProvenanceVisit

LIST = '/api/v1/marketplace/posts/'
ORGS = '/api/v1/accounts/organizations/'
HERE = (-4.3000, 15.3000)
NEAR = f'{HERE[0]},{HERE[1]}'


def rows(response):
    return response.data['results'] if isinstance(response.data, dict) else response.data


class GeoBase(MarketplaceTestBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.visitor = User.objects.create_user(email='visitor@example.com', password='x', full_name='Visiteur')
        self.stranger = User.objects.create_user(email='stranger@example.com', password='x', full_name='Tiers')

    def consent(self, user=None):
        self.client.force_authenticate(user or self.visitor)
        response = self.client.put(reverse('geo_consent'), {'granted': True}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def place(self, target_type, target_id, lat, lng):
        GeoPoint.objects.create(target_type=target_type, target_id=target_id, lat=lat, lng=lng)


class ConsentTests(GeoBase):
    def test_requires_authentication(self):
        self.assertEqual(self.client.get(reverse('geo_consent')).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_grant_and_revoke_are_audited(self):
        self.client.force_authenticate(self.visitor)
        self.assertFalse(self.client.get(reverse('geo_consent')).data['granted'])
        self.client.put(reverse('geo_consent'), {'granted': True}, format='json')
        self.assertTrue(self.client.get(reverse('geo_consent')).data['granted'])
        self.client.put(reverse('geo_consent'), {'granted': False}, format='json')
        self.assertFalse(self.client.get(reverse('geo_consent')).data['granted'])
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertTrue({services.ACTION_CONSENT_GRANTED, services.ACTION_CONSENT_REVOKED} <= actions)

    def test_invalid_body(self):
        self.client.force_authenticate(self.visitor)
        self.assertEqual(self.client.put(reverse('geo_consent'), {'granted': 'peut-etre'}, format='json').status_code, 400)
        self.assertEqual(self.client.put(reverse('geo_consent'), {}, format='json').status_code, 400)

    def test_revocation_erases_provenance_rows(self):
        self.consent()
        offer = self.make_offer()
        self.visitor.commune_id = self.commune.id
        self.visitor.save()
        self.assertTrue(services.record_visit(self.visitor, services.TARGET_OFFER, offer.pk))
        self.client.put(reverse('geo_consent'), {'granted': False}, format='json')
        self.assertEqual(ProvenanceVisit.objects.count(), 0)


class PointTests(GeoBase):
    def url(self, kind, pk):
        return reverse('geo_point', args=[kind, pk])

    def test_owner_sets_rounded_point_never_returned(self):
        offer = self.make_offer()
        self.client.force_authenticate(self.seller)
        response = self.client.put(self.url('offer', offer.pk), {'lat': -4.30123456, 'lng': 15.30987654}, format='json')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        point = GeoPoint.objects.get(target_id=offer.pk)
        self.assertNotEqual((point.lat, point.lng), (-4.30123456, 15.30987654))  # jamais la valeur exacte
        self.assertLess(services.haversine_km(-4.30123456, 15.30987654, point.lat, point.lng), 0.5)
        self.assertTrue(AuditLog.objects.filter(action=services.ACTION_POINT_SET).exists())
        public = self.client.get(f'{LIST}{offer.pk}/')
        self.assertNotIn('lat', public.content.decode())
        self.assertNotIn(str(point.lat), public.content.decode())

    def test_stranger_refused(self):
        offer = self.make_offer()
        self.client.force_authenticate(self.stranger)
        response = self.client.put(self.url('offer', offer.pk), {'lat': -4.3, 'lng': 15.3}, format='json')
        self.assertIn(response.status_code, (403, 404))
        self.assertEqual(GeoPoint.objects.count(), 0)

    def test_anonymous_refused(self):
        offer = self.make_offer()
        self.assertEqual(self.client.put(self.url('offer', offer.pk), {'lat': 1, 'lng': 1}, format='json').status_code, 401)

    def test_invalid_coordinates(self):
        offer = self.make_offer()
        self.client.force_authenticate(self.seller)
        for body in ({'lat': 95, 'lng': 0}, {'lat': 0, 'lng': 200}, {'lat': 'x', 'lng': 1}, {}):
            self.assertEqual(self.client.put(self.url('offer', offer.pk), body, format='json').status_code, 400, body)

    def test_unknown_kind_404(self):
        self.client.force_authenticate(self.seller)
        self.assertEqual(self.client.put(self.url('event', self.seller.pk), {'lat': 1, 'lng': 1}, format='json').status_code, 404)

    def test_organization_owner_and_clear(self):
        org = Organization.objects.create(name='Atelier Geo', org_type='ONG')
        Membership.objects.create(organization=org, user=self.seller, role='OWNER')
        self.client.force_authenticate(self.seller)
        self.assertEqual(self.client.put(self.url('organization', org.pk), {'lat': -4.3, 'lng': 15.3}, format='json').status_code, 204)
        self.assertEqual(GeoPoint.objects.count(), 1)
        self.assertEqual(self.client.delete(self.url('organization', org.pk)).status_code, 204)
        self.assertEqual(GeoPoint.objects.count(), 0)
        self.client.force_authenticate(self.stranger)
        self.assertEqual(self.client.put(self.url('organization', org.pk), {'lat': -4.3, 'lng': 15.3}, format='json').status_code, 403)

    def test_grid_is_configurable(self):
        GeoSettings.objects.update_or_create(pk=GeoSettings.SINGLETON_ID, defaults={'grid_km': 5})
        offer = self.make_offer()
        self.client.force_authenticate(self.seller)
        self.client.put(self.url('offer', offer.pk), {'lat': -4.3, 'lng': 15.3}, format='json')
        point = GeoPoint.objects.get(target_id=offer.pk)
        self.assertGreater(services.haversine_km(-4.3, 15.3, point.lat, point.lng), 0.01)


class NearOffersTests(GeoBase):
    def setUp(self):
        super().setUp()
        self.close = self.make_offer(title='Offre toute proche ici')
        self.mid = self.make_offer(title='Offre à quelques km')
        self.far = self.make_offer(title='Offre très lointaine ici')
        self.nopoint = self.make_offer(title='Offre sans position ici')
        self.place('OFFER', self.close.pk, -4.3010, 15.3000)
        self.place('OFFER', self.mid.pk, -4.3450, 15.3000)  # ~5 km
        self.place('OFFER', self.far.pk, -3.3, 15.3)  # ~111 km

    def test_without_consent_refused_and_no_coordinates_used(self):
        for client_user in (None, self.visitor):
            self.client.force_authenticate(client_user)
            response = self.client.get(LIST, {'near': NEAR})
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(response.data['code'], 'geo_consent_required')

    def test_revoked_consent_refused(self):
        self.consent()
        self.client.put(reverse('geo_consent'), {'granted': False}, format='json')
        self.assertEqual(self.client.get(LIST, {'near': NEAR}).status_code, 403)

    def test_filter_sort_and_rounded_distance(self):
        self.consent()
        response = self.client.get(LIST, {'near': NEAR, 'radius_km': 10})
        self.assertEqual(response.status_code, 200, response.data)
        data = rows(response)
        self.assertEqual([r['title'] for r in data], ['Offre toute proche ici', 'Offre à quelques km'])
        for row in data:
            self.assertEqual(row['distance_km'] % 0.5, 0)
        self.assertLessEqual(data[0]['distance_km'], 0.5)
        self.assertNotIn('lat', data[0])

    def test_radius_default_and_max_from_settings(self):
        self.consent()
        GeoSettings.objects.update_or_create(
            pk=GeoSettings.SINGLETON_ID, defaults={'default_radius_km': 2, 'max_radius_km': 8},
        )
        self.assertEqual(len(rows(self.client.get(LIST, {'near': NEAR}))), 1)  # défaut 2 km
        self.assertEqual(len(rows(self.client.get(LIST, {'near': NEAR, 'radius_km': 1000}))), 2)  # plafonné à 8 km

    def test_invalid_parameters(self):
        self.consent()
        for params in ({'near': 'abc,def'}, {'near': '95,0'}, {'near': '1,2,3'}, {'near': NEAR, 'radius_km': '-3'},
                       {'near': NEAR, 'radius_km': 'x'}, {'near': NEAR, 'radius_km': 'nan'}):
            self.assertEqual(self.client.get(LIST, params).status_code, 400, params)

    def test_sort_distance_requires_near(self):
        response = self.client.get(LIST, {'sort': 'distance'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'near_required')

    def test_other_sort_keeps_filter_and_adds_distance(self):
        self.consent()
        response = self.client.get(LIST, {'near': NEAR, 'radius_km': 10, 'sort': 'price_asc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(rows(response)), 2)
        self.assertTrue(all('distance_km' in r for r in rows(response)))

    def test_commune_uuid_near_still_works_without_consent(self):
        response = self.client.get(LIST, {'near': str(self.commune.id)})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('distance_km', rows(response)[0])

    def test_coordinates_not_stored_or_logged(self):
        self.consent()
        with self.assertNoLogs(level='DEBUG'):
            self.client.get(LIST, {'near': '-4.31234,15.31234'})
        self.assertEqual(GeoPoint.objects.count(), 3)
        self.assertFalse(AuditLog.objects.filter(details__contains='4.3123').exists())


class NearOrganizationsTests(GeoBase):
    def make_org(self, name):
        org = Organization.objects.create(name=name, org_type='ONG')
        Membership.objects.create(organization=org, user=self.seller, role='OWNER')
        return org

    def test_near_organizations(self):
        near, far = self.make_org('Org proche'), self.make_org('Org loin')
        self.place('ORGANIZATION', near.pk, -4.302, 15.3)
        self.place('ORGANIZATION', far.pk, -2.0, 15.3)
        self.assertEqual(self.client.get(ORGS, {'near': NEAR}).status_code, 403)
        self.consent()
        response = self.client.get(ORGS, {'near': NEAR, 'radius_km': 20})
        self.assertEqual(response.status_code, 200, response.data)
        data = rows(response)
        self.assertEqual([r['name'] for r in data], ['Org proche'])
        self.assertEqual(data[0]['distance_km'] % 0.5, 0)
        self.assertEqual(self.client.get(ORGS, {'near': 'x,y'}).status_code, 400)


class ProvenanceTests(GeoBase):
    def make_visitors(self, count):
        for i in range(count):
            user = User.objects.create_user(
                email=f'v{i}@example.com', password='x', full_name='V', commune_id=self.commune.id, city_id=self.city.id,
            )
            self.consent(user)
            services.record_visit(user, services.TARGET_OFFER, self.offer.pk)

    def setUp(self):
        super().setUp()
        self.offer = self.make_offer()

    def stats(self):
        self.client.force_authenticate(self.seller)
        response = self.client.get(reverse('geo_provenance', args=['offer', self.offer.pk]))
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_zone_hidden_below_threshold(self):
        self.make_visitors(9)
        data = self.stats()
        self.assertEqual((data['communes'], data['cities']), ([], []))
        self.assertEqual(data['min_count'], 10)
        self.assertNotIn('visitor', str(data))

    def test_zone_shown_at_threshold(self):
        self.make_visitors(10)
        data = self.stats()
        self.assertEqual(data['communes'], [{'commune_id': self.commune.id, 'count': 10}])
        self.assertEqual(data['cities'][0]['count'], 10)

    def test_threshold_is_configurable(self):
        self.make_visitors(3)
        GeoSettings.objects.update_or_create(pk=GeoSettings.SINGLETON_ID, defaults={'provenance_min_count': 3})
        self.assertEqual(self.stats()['communes'][0]['count'], 3)

    def test_visitor_counted_once_and_needs_consent(self):
        user = User.objects.create_user(email='solo@example.com', password='x', full_name='S', commune_id=self.commune.id)
        self.assertFalse(services.record_visit(user, services.TARGET_OFFER, self.offer.pk))  # pas de consentement
        self.consent(user)
        self.assertTrue(services.record_visit(user, services.TARGET_OFFER, self.offer.pk))
        self.assertFalse(services.record_visit(user, services.TARGET_OFFER, self.offer.pk))
        self.assertEqual(ProvenanceVisit.objects.count(), 1)

    def test_retrieve_records_visit_for_consenting_visitor(self):
        self.visitor.commune_id = self.commune.id
        self.visitor.save()
        self.consent()
        self.assertEqual(self.client.get(f'{LIST}{self.offer.pk}/').status_code, 200)
        self.assertEqual(ProvenanceVisit.objects.count(), 1)

    def test_only_owner_reads_provenance(self):
        self.client.force_authenticate(self.stranger)
        self.assertIn(self.client.get(reverse('geo_provenance', args=['offer', self.offer.pk])).status_code, (403, 404))
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(reverse('geo_provenance', args=['offer', self.offer.pk])).status_code, 401)


class MathTests(GeoBase):
    def test_haversine_and_rounding(self):
        self.assertAlmostEqual(services.haversine_km(0, 0, 0, 1), 111.19, places=1)
        self.assertEqual(services.round_distance(1.3, 0.5), 1.5)
        self.assertEqual(services.round_distance(0.2, 0.5), 0.0)

    def test_truncation_keeps_the_nearest_candidates(self):
        import uuid

        ids = {name: uuid.uuid4() for name in ('far', 'mid', 'close')}
        # Insérés du plus lointain au plus proche : sans tri, la troncature à 2 garderait les plus lointains.
        self.place('offer', ids['far'], HERE[0] + 0.05, HERE[1])
        self.place('offer', ids['mid'], HERE[0] + 0.02, HERE[1])
        self.place('offer', ids['close'], HERE[0] + 0.001, HERE[1])
        near = services.NearQuery(HERE[0], HERE[1], 20, 0.5, 2)
        self.assertEqual(list(services.nearby('offer', near)), [ids['close'], ids['mid']])

"""DEMO-B (L1-05, L1-06, L1-09) : « Sur devis », type de vendeur, filtres, tris, partage Open Graph."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from apps.identity.models import Membership, Organization, User
from apps.reviews.models import Review, ReviewSettings

from .models import ContactEvent, MarketplaceSettings, Offer
from .tests import MarketplaceTestBase

LIST = '/api/v1/marketplace/posts/'


def rows(response):
    return response.data['results'] if isinstance(response.data, dict) else response.data


class DemoBBase(MarketplaceTestBase):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user(email='owner@example.com', password='x', full_name='Patron Org')
        self.org = Organization.objects.create(name='Atelier X', org_type='ONG', description='Une ONG utile')
        Membership.objects.create(organization=self.org, user=self.owner, role='OWNER')
        self.org_b = Organization.objects.create(name='Boutique B', org_type='BOUTIQUE')
        Membership.objects.create(organization=self.org_b, user=self.owner, role='OWNER')

    def org_offer(self, org=None, **kwargs):
        return self.make_offer(
            seller_context_type='ORGANIZATION', seller_context_id=(org or self.org).pk, created_by=self.owner, **kwargs,
        )

    def titles(self, **params):
        response = self.client.get(LIST, params)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return [r['title'] for r in rows(response)]

    def assert_400(self, code, field=None, **params):
        response = self.client.get(LIST, params)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertEqual(response.data['code'], code)
        self.assertEqual(response.data['field'], field or list(params)[0])
        self.assertTrue(response.data['detail'])

    def rate(self, offer, values):
        ReviewSettings.objects.filter(pk=ReviewSettings.get_solo().pk).update(min_reviews_to_display=2)
        for i, value in enumerate(values):
            user = User.objects.create_user(email=f'r{offer.pk}{i}@example.com', password='x', full_name='R')
            contact = ContactEvent.objects.create(offer=offer, sender=user, message='Bonjour')
            Review.objects.create(
                offer_id=offer.id, user=user, seller_context_type=offer.seller_context_type,
                seller_context_id=offer.seller_context_id, contact_event_id=contact.id, contact_channel='MESSAGE',
                contact_recorded_at=contact.created_at, offer_rating=value, seller_rating=value,
                content='Avis suffisamment long pour être valide.',
            )


class QuoteOnlyTests(DemoBBase):
    def create(self, **overrides):
        self.client.force_authenticate(self.seller)
        payload = self.offer_payload(**overrides)
        return self.client.post(reverse('offer-list'), payload)

    def test_quote_only_offer_needs_no_price(self):
        payload = self.offer_payload(is_quote_only=True)
        del payload['price']
        self.client.force_authenticate(self.seller)
        response = self.client.post(reverse('offer-list'), payload)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(response.data['is_quote_only'])
        self.assertIsNone(response.data['price'])
        detail = self.client.get(reverse('offer-detail', args=[response.data['id']]))
        self.assertIsNone(detail.data['price'])

    def test_quote_only_with_a_price_is_refused(self):
        response = self.create(is_quote_only=True, price=10)
        self.assertEqual(response.status_code, 400)
        self.assertIn('price', response.data)

    def test_quote_only_accepts_an_explicit_null_price(self):
        self.client.force_authenticate(self.seller)
        payload = self.offer_payload(is_quote_only=True)
        payload['price'] = ''
        self.assertEqual(self.client.post(reverse('offer-list'), payload).status_code, 201)

    def test_priced_offer_without_price_is_refused(self):
        payload = self.offer_payload()
        del payload['price']
        self.client.force_authenticate(self.seller)
        response = self.client.post(reverse('offer-list'), payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn('price', response.data)

    def test_negative_price_is_refused(self):
        response = self.create(price=-5)
        self.assertEqual(response.status_code, 400)
        self.assertIn('price', response.data)

    def test_a_price_in_cdf_has_no_decimals(self):
        response = self.create(price='1500.50', currency='CDF')
        self.assertEqual(response.status_code, 400)
        self.assertIn('price', response.data)
        self.assertEqual(self.create(price='1500.00', currency='CDF').status_code, 201)
        self.assertEqual(self.create(price='1500.50', currency='USD').status_code, 201)

    def test_changing_only_the_price_or_the_currency_follows_the_same_rule(self):
        offer = self.make_offer(price='12.50', currency='USD')
        self.client.force_authenticate(self.seller)
        url = reverse('offer-detail', args=[offer.id])
        self.assertEqual(self.client.patch(url, {'currency': 'CDF'}).status_code, 400)
        self.assertEqual(self.client.patch(url, {'currency': 'CDF', 'price': '30000'}).status_code, 200)
        self.assertEqual(self.client.patch(url, {'price': '30000.25'}).status_code, 400)

    def test_an_older_offer_with_cdf_decimals_stays_editable(self):
        offer = self.make_offer(price='1500.50', currency='CDF')
        self.client.force_authenticate(self.seller)
        response = self.client.patch(reverse('offer-detail', args=[offer.id]), {'title': 'Un autre titre correct'})
        self.assertEqual(response.status_code, 200, response.data)

    def test_switching_between_quote_and_price(self):
        offer = self.make_offer(price=50)
        self.client.force_authenticate(self.seller)
        url = reverse('offer-detail', args=[offer.id])
        response = self.client.patch(url, {'is_quote_only': True})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data['price'])
        # Retour à un prix : le prix est exigé.
        self.assertEqual(self.client.patch(url, {'is_quote_only': False}).status_code, 400)
        response = self.client.patch(url, {'is_quote_only': False, 'price': 70})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['price'], '70.00')
        self.assertFalse(response.data['is_quote_only'])

    def test_editing_another_field_keeps_a_quote_offer_quote_only(self):
        offer = self.make_offer(is_quote_only=True, price=0)
        self.client.force_authenticate(self.seller)
        response = self.client.patch(reverse('offer-detail', args=[offer.id]), {'title': 'Nouveau titre valide'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['is_quote_only'])
        self.assertIsNone(response.data['price'])


class SellerTypeTests(DemoBBase):
    def test_seller_type_is_exposed_without_private_data(self):
        self.make_offer(title='Offre personnelle')
        self.org_offer(title='Offre organisation ONG')
        data = {r['title']: r for r in rows(self.client.get(LIST))}
        personal, org = data['Offre personnelle'], data['Offre organisation ONG']
        self.assertEqual((personal['seller_type'], personal['seller_type_label']), ('USER', 'Particulier'))
        self.assertIsNone(personal['seller_org_type'])
        self.assertIsNone(personal['seller_org_type_label'])
        self.assertEqual((org['seller_type'], org['seller_type_label']), ('ORGANIZATION', 'Organisation'))
        self.assertEqual((org['seller_org_type'], org['seller_org_type_label']), ('ONG', 'ONG'))
        flat = str(personal) + str(org)
        for secret in ('owner@example.com', 'seller@example.com', 'phone', 'nif'):
            self.assertNotIn(secret, flat)

    def test_filter_by_seller_type_alone(self):
        self.make_offer(title='Offre personnelle')
        self.org_offer(title='Offre organisation ONG')
        self.assertEqual(self.titles(seller_type='USER'), ['Offre personnelle'])
        self.assertEqual(self.titles(seller_type='ORGANIZATION'), ['Offre organisation ONG'])
        self.assertEqual(self.titles(seller_type='PROVIDER'), [])
        self.assert_400('invalid_seller_type', seller_type='NOPE')

    def test_filter_by_organization_type(self):
        self.make_offer(title='Offre personnelle')
        self.org_offer(title='Offre organisation ONG')
        self.org_offer(self.org_b, title='Offre boutique B')
        self.assertEqual(self.titles(org_type='ONG'), ['Offre organisation ONG'])
        self.assertEqual(self.titles(org_type='BOUTIQUE'), ['Offre boutique B'])
        self.assertEqual(self.titles(org_type='ENTREPRISE'), [])
        self.assertEqual(self.titles(org_type='ONG', seller_type='USER'), [])
        self.assertEqual(self.titles(org_type='ONG', seller_type='ORGANIZATION'), ['Offre organisation ONG'])
        response = self.client.get(LIST, {'org_type': 'INCONNU'})
        self.assertEqual(response.status_code, 400)


class FilterTests(DemoBBase):
    def setUp(self):
        super().setUp()
        self.city2 = self.city.__class__.objects.create(name='Lubumbashi')
        self.commune2 = self.commune.__class__.objects.create(city=self.city2, name='Katuba')
        self.category2 = self.category.__class__.objects.create(name='Mode', slug='mode')
        self.a = self.make_offer(title='Offre A pas chère', price=10)
        self.b = self.make_offer(title='Offre B milieu', price=50, commune_id=self.commune2.id, category_id=self.category2.id)
        self.c = self.make_offer(title='Offre C chère', price=100)
        self.q = self.make_offer(title='Offre D sur devis', price=0, is_quote_only=True)

    def test_price_range_bounds_are_inclusive_and_exclude_quote_offers(self):
        self.assertEqual(set(self.titles(price_min=10, price_max=50)), {'Offre A pas chère', 'Offre B milieu'})
        self.assertEqual(set(self.titles(price_min=100)), {'Offre C chère'})
        self.assertEqual(set(self.titles(price_max=0)), set())
        self.assertNotIn('Offre D sur devis', self.titles(price_max=1000))

    def test_invalid_prices_are_400(self):
        self.assert_400('invalid_price', price_min='abc')
        self.assert_400('invalid_price', price_max='NaN')
        self.assert_400('invalid_price', price_min='-1')
        self.assert_400('invalid_price_range', price_min='50', price_max='10')

    def test_quote_only_filter(self):
        self.assertEqual(self.titles(quote_only='true'), ['Offre D sur devis'])
        self.assertNotIn('Offre D sur devis', self.titles(quote_only='false'))
        self.assert_400('invalid_filter', quote_only='peut-etre')

    def test_city_commune_and_category_filters_combine(self):
        self.assertEqual(self.titles(city=str(self.city2.id)), ['Offre B milieu'])
        self.assertEqual(self.titles(city=self.city2.slug), ['Offre B milieu'])
        self.assertEqual(self.titles(commune=str(self.commune2.id)), ['Offre B milieu'])
        self.assertEqual(self.titles(category=self.category2.slug), ['Offre B milieu'])
        self.assertEqual(self.titles(category=str(self.category2.id), city=str(self.city2.id), price_max=60), ['Offre B milieu'])
        self.assertEqual(self.titles(category=str(self.category2.id), city=str(self.city.id)), [])
        self.assertEqual(self.titles(category='inconnue'), [])
        self.assert_400('invalid_commune', commune='abc')

    def test_other_invalid_values_are_400(self):
        self.assert_400('invalid_currency', currency='EUR')
        self.assert_400('invalid_condition', condition='CASSE')
        self.assert_400('invalid_post_type', post_type='X')
        self.assert_400('invalid_seller', seller='abc')

    def test_post_type_filter(self):
        service = self.make_offer(title='Offre de service', offer_type='SERVICE')
        self.assertEqual(self.titles(post_type='SERVICE'), [service.title])

    def test_pagination_envelope(self):
        response = self.client.get(LIST, {'page': 1, 'page_size': 2, 'price_min': 0})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(len(response.data['results']), 2)
        self.assertEqual(self.client.get(LIST, {'page': 1, 'page_size': 2, 'sort': 'rating'}).data['count'], 4)

    def test_search_still_works(self):
        self.assertEqual(self.titles(search='milieu'), ['Offre B milieu'])


class SortTests(DemoBBase):
    def setUp(self):
        super().setUp()
        self.low = self.make_offer(title='Offre basse note', price=30, visibility_score=1.0)
        self.high = self.make_offer(title='Offre haute note', price=10, visibility_score=5.0)
        self.none = self.make_offer(title='Offre sans note', price=20, visibility_score=9.0)
        self.quote = self.make_offer(title='Offre sur devis', price=0, is_quote_only=True, visibility_score=0.5)
        self.rate(self.low, [2, 2])
        self.rate(self.high, [5, 4])
        Offer.objects.filter(pk=self.none.pk).update(created_at=timezone.now() - timedelta(days=3))

    def test_default_order_is_organic_and_ignores_ratings(self):
        self.assertEqual(
            self.titles(), ['Offre sans note', 'Offre haute note', 'Offre basse note', 'Offre sur devis'],
        )
        self.assertEqual(self.titles(sort='relevance'), self.titles())
        # Les anciens paramètres de note restent sans effet.
        self.assertEqual(self.titles(ordering='-offer_rating'), self.titles())
        self.assertEqual(self.titles(ordering='-seller_rating'), self.titles())

    def test_sort_recent(self):
        self.assertEqual(self.titles(sort='recent')[-1], 'Offre sans note')

    def test_sort_by_price_puts_quote_offers_last(self):
        self.assertEqual(
            self.titles(sort='price_asc'),
            ['Offre haute note', 'Offre sans note', 'Offre basse note', 'Offre sur devis'],
        )
        self.assertEqual(
            self.titles(sort='price_desc'),
            ['Offre basse note', 'Offre sans note', 'Offre haute note', 'Offre sur devis'],
        )
        self.assertEqual(self.titles(ordering='price')[-1], 'Offre sur devis')

    def test_sort_by_rating_is_explicit_and_puts_unrated_last(self):
        self.assertEqual(
            self.titles(sort='rating'),
            ['Offre haute note', 'Offre basse note', 'Offre sans note', 'Offre sur devis'],
        )

    def test_sort_by_rating_paginates_and_combines_with_filters(self):
        page1 = self.client.get(LIST, {'sort': 'rating', 'page': 1, 'page_size': 2})
        page2 = self.client.get(LIST, {'sort': 'rating', 'page': 2, 'page_size': 2})
        self.assertEqual([r['title'] for r in page1.data['results']], ['Offre haute note', 'Offre basse note'])
        self.assertEqual([r['title'] for r in page2.data['results']], ['Offre sans note', 'Offre sur devis'])
        self.assertEqual(self.titles(sort='rating', price_min=25), ['Offre basse note'])

    def test_min_rating_is_an_explicit_filter(self):
        self.assertEqual(self.titles(min_rating='4'), ['Offre haute note'])
        self.assertEqual(self.titles(min_rating='4.5'), ['Offre haute note'])
        self.assertEqual(self.titles(min_rating='4.6'), [])
        self.assertEqual(set(self.titles(min_rating='2')), {'Offre haute note', 'Offre basse note'})
        self.assertEqual(len(self.titles()), 4)

    def test_invalid_sort_and_rating_are_400(self):
        self.assert_400('invalid_sort', sort='trust_score')
        self.assert_400('invalid_rating', min_rating='6')
        self.assert_400('invalid_rating', min_rating='0')
        self.assert_400('invalid_rating', min_rating='abc')

    def test_hidden_reviews_do_not_count(self):
        Review.objects.filter(offer_id=self.high.id).update(is_hidden=True)
        self.assertEqual(self.titles(min_rating='4'), [])


class ShareMetaTests(DemoBBase):
    def url(self, offer_id):
        return f'/api/v1/marketplace/posts/{offer_id}/share-meta/'

    def test_offer_share_meta(self):
        MarketplaceSettings.objects.update_or_create(
            pk=MarketplaceSettings.SINGLETON_ID, defaults={'public_site_url': 'https://connecteplus.cd/'},
        )
        offer = self.make_offer(title='Titre de partage', price=20, description='mot ' * 100)
        response = self.client.get(self.url(offer.id))
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual(data['type'], 'offer')
        self.assertEqual(data['title'], 'Titre de partage')
        self.assertLessEqual(len(data['description']), 160)
        self.assertTrue(data['description'].endswith('…'))
        self.assertNotIn('\n', data['description'])
        self.assertTrue(data['image'].startswith('http'))
        self.assertTrue(data['image'].endswith('.webp'))
        self.assertEqual(data['url'], f'https://connecteplus.cd/post/{offer.id}')
        self.assertEqual(data['price'], {'amount': '20.00', 'currency': 'USD'})
        self.assertFalse(data['is_quote_only'])
        self.assertIn('public', response['Cache-Control'])
        # La route est aussi publique pour un visiteur anonyme et ne compte aucune vue.
        offer.refresh_from_db()
        self.assertEqual(offer.views_count, 0)

    def test_short_description_is_kept_and_quote_has_no_price(self):
        offer = self.make_offer(price=0, is_quote_only=True)
        data = self.client.get(self.url(offer.id)).data
        self.assertEqual(data['description'], offer.description)
        self.assertIsNone(data['price'])
        self.assertTrue(data['is_quote_only'])

    def test_truncation_limit_comes_from_settings(self):
        MarketplaceSettings.objects.update_or_create(
            pk=MarketplaceSettings.SINGLETON_ID, defaults={'share_description_max_length': 40},
        )
        offer = self.make_offer(description='mot ' * 100)
        self.assertLessEqual(len(self.client.get(self.url(offer.id)).data['description']), 40)

    def test_site_url_falls_back_to_the_first_cors_origin(self):
        offer = self.make_offer()
        url = self.client.get(self.url(offer.id)).data['url']
        self.assertTrue(url.endswith(f'/post/{offer.id}'))
        self.assertTrue(url.startswith('http'))

    def test_non_public_offers_give_a_uniform_404(self):
        cases = {
            'paused': dict(is_active=False, status=Offer.STATUS_PAUSED),
            'sold': dict(is_active=False, status=Offer.STATUS_SOLD),
            'expired': dict(is_active=False, status=Offer.STATUS_EXPIRED),
            'late': dict(expires_at=timezone.now() - timedelta(hours=1)),
            'deleted': dict(is_deleted=True),
            'hidden': dict(is_active=False, is_hidden_by_moderation=True),
            'seller_not_public': dict(seller_is_public=False),
        }
        bodies = set()
        for name, fields in cases.items():
            with self.subTest(name):
                offer = self.make_offer(**fields)
                response = self.client.get(self.url(offer.id))
                self.assertEqual(response.status_code, 404)
                bodies.add(str(response.data))
        unknown = self.client.get(self.url('11111111-1111-1111-1111-111111111111'))
        self.assertEqual(unknown.status_code, 404)
        bodies.add(str(unknown.data))
        self.assertEqual(len(bodies), 1)
        self.assertEqual(self.client.get('/api/v1/marketplace/posts/pas-un-uuid/share-meta/').status_code, 404)

    def test_organization_share_meta(self):
        self.org_offer()
        response = self.client.get(f'/api/v1/marketplace/sellers/organization/{self.org.pk}/share-meta/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['type'], 'seller')
        self.assertEqual(response.data['title'], 'Atelier X')
        self.assertEqual(response.data['description'], 'Une ONG utile')
        self.assertEqual(response.data['org_type'], 'ONG')
        self.assertTrue(response.data['url'].endswith(f'/seller/organization/{self.org.pk}'))
        self.assertNotIn('owner@example.com', str(response.data))

    def test_unknown_or_non_public_seller_gives_404(self):
        for path in (
            f'organization/{self.org.pk}x', 'organization/11111111-1111-1111-1111-111111111111',
            'nope/11111111-1111-1111-1111-111111111111',
            f'user/{self.seller.pk}',  # aucune offre publique : pas de page publique (règle 10)
        ):
            with self.subTest(path):
                response = self.client.get(f'/api/v1/marketplace/sellers/{path}/share-meta/')
                self.assertEqual(response.status_code, 404)
        Organization.objects.filter(pk=self.org_b.pk).update(lifecycle_status='SUSPENDED')
        self.assertEqual(
            self.client.get(f'/api/v1/marketplace/sellers/organization/{self.org_b.pk}/share-meta/').status_code, 404,
        )

    def test_canonical_fields_on_offers(self):
        offer = self.make_offer()
        data = self.client.get(reverse('offer-detail', args=[offer.id])).data
        self.assertEqual(data['canonical_path'], f'/post/{offer.id}')
        self.assertTrue(data['canonical_url'].endswith(f'/post/{offer.id}'))

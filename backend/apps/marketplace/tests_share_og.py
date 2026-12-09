"""L1-12-OG : pages HTML d'aperçu Open Graph (`/api/v1/share/<kind>/<id>/`, servies par `apps.social`)."""
import uuid

from django.test import override_settings

from .models import Offer
from .tests_demo_b import DemoBBase

BASE = 'https://front.example.org'


@override_settings(SOCIAL_PUBLIC_BASE_URL=BASE)
class ShareOgTests(DemoBBase):
    def get(self, path):
        return self.client.get(f'/api/v1/share/{path}/')

    def test_offer_tags_present(self):
        offer = self.make_offer(title='Belle chaise', price=20, description='Solide et confortable')
        response = self.get(f'offer/{offer.id}')
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/html', response['Content-Type'])
        html = response.content.decode()
        for needle in ('property="og:title" content="Belle chaise"', 'property="og:description"', 'property="og:type"',
                       f'property="og:url" content="{BASE}/post/{offer.id}"', 'name="twitter:card"',
                       f'http-equiv="refresh" content="0;url={BASE}/post/{offer.id}"'):
            self.assertIn(needle, html)
        self.assertNotIn('20.00', html)  # pas de prix
        self.assertEqual(response['Cache-Control'], 'public, max-age=60')
        self.assertNotIn('Set-Cookie', response)
        self.assertNotIn('Access-Control-Allow-Origin', response)

    def test_xss_escaped(self):
        offer = self.make_offer(title='"><script>alert(1)</script>', description='<img src=x onerror=alert(2)>')
        html = self.get(f'offer/{offer.id}').content.decode()
        self.assertNotIn('<script>', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;script&gt;', html)

    def test_seller_organization(self):
        html = self.get(f'seller/organization/{self.org.pk}').content.decode()
        self.assertIn('property="og:title" content="Atelier X"', html)
        self.assertIn(f'{BASE}/seller/organization/{self.org.pk}', html)

    def test_not_found_uniform(self):
        for path in (f'offer/{uuid.uuid4()}', 'offer/pas-un-uuid', f'event/{uuid.uuid4()}', 'event/xyz',
                     f'job/{uuid.uuid4()}', f'campaign/{uuid.uuid4()}', 'seller/organization/inconnu',
                     f'seller/organization/{uuid.uuid4()}', f'inconnu/{uuid.uuid4()}'):
            with self.subTest(path=path):
                response = self.get(path)
                self.assertEqual(response.status_code, 404)
                self.assertNotIn('og:title', response.content.decode())

    def test_unpublished_offer_not_served(self):
        offer = self.make_offer(title='Secret')
        Offer.objects.filter(pk=offer.pk).update(status=Offer.STATUS_PAUSED)
        response = self.get(f'offer/{offer.id}')
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('Secret', response.content.decode())

    def test_post_refused(self):
        self.assertEqual(self.client.post(f'/api/v1/share/offer/{uuid.uuid4()}/', {}).status_code, 405)

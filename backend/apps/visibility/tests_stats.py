"""Statistiques de visibilité (L1-14, DEMO-G) : séries et comparaison, droits, isolation entre organisations,
affichages et clics sponsorisés (anti-gonflage, sans identifiant de visiteur), export CSV."""
import csv
import io
from datetime import timedelta

from django.core.cache import cache, caches
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.follows.models import Follow
from apps.identity.models import Membership, Organization, User
from apps.marketplace.models import ContactEvent, Favorite
from apps.moderation.models import AuditLog
from apps.payments.models import Promotion
from apps.payments.tests_promotions import PromotionBase
from apps.payments.tests_support import ctx_header

from . import reporting
from .models import DailySponsoredCounter, DailyVisibilityCounter, VisibilitySettings

STATS = '/api/v1/stats/'
SPONSORED = '/api/v1/promotions/sponsored/'
EVENTS = '/api/v1/promotions/sponsored/events/'
LOCMEM = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'demo-g'},
    # Le marqueur anti-gonflage vit dans le cache partagé (en production : table `django_cache`).
    'shared': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'demo-g-shared'},
}


class StatsBase(PromotionBase):
    def setUp(self):
        super().setUp()
        self.org_offer = self.make_offer(
            seller_context_type='ORGANIZATION', seller_context_id=self.org.pk, created_by=self.owner,
            title='Offre de l atelier',
        )
        self.headers = ctx_header('ORGANIZATION', self.org.pk)
        self.today = timezone.localdate()

    def counter(self, offer, days_ago, **values):
        return DailyVisibilityCounter.objects.create(
            offer_id=offer.pk, seller_context_type=offer.seller_context_type,
            seller_context_id=offer.seller_context_id, date=self.today - timedelta(days=days_ago), **values,
        )

    def get(self, path, user=None, **headers):
        return self.client_for(user or self.owner).get(f'{STATS}{path}', **headers)

    def other_organization(self):
        user = User.objects.create_user(email='rival@example.com', password='x', full_name='Concurrent')
        organization = Organization.objects.create(name='Concurrent', org_type='ENTREPRISE')
        Membership.objects.create(organization=organization, user=user, role='OWNER')
        return user, organization

    def org_promotion(self):
        response = self.buy(target_id=self.org_offer.pk, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        return Promotion.objects.get(pk=response.json()['id'])


class SeriesTests(StatsBase):
    def test_offer_series_and_comparison_with_the_previous_period(self):
        self.counter(self.org_offer, 0, views=5, shares=1, contacts=2)
        self.counter(self.org_offer, 6, views=3)
        self.counter(self.org_offer, 7, views=4)  # période précédente
        Favorite.objects.create(user=self.buyer, offer=self.org_offer)
        body = self.get(f'offers/{self.org_offer.pk}/?days=7').json()
        self.assertEqual(len(body['series']), 7)
        self.assertEqual(body['series'][-1], {
            'date': self.today.isoformat(), 'views': 5, 'contacts': 2, 'shares': 1, 'favorites': 1,
        })
        self.assertEqual(body['totals']['views'], {'current': 8, 'previous': 4, 'change_percent': 100.0})
        self.assertIsNone(body['totals']['contacts']['change_percent'])  # rien avant : pas de pourcentage
        self.assertEqual(body['previous_period']['to'], (self.today - timedelta(days=7)).isoformat())
        self.assertNotIn('new_followers', body['series'][0])
        self.assertEqual(body['sponsored']['label'], 'Sponsorisé')

    def test_default_period_90_days_and_invalid_values(self):
        self.assertEqual(len(self.get(f'offers/{self.org_offer.pk}/').json()['series']), 30)
        self.assertEqual(len(self.get(f'offers/{self.org_offer.pk}/?days=90').json()['series']), 90)
        for bad in ('8', '0', '-7', 'abc', ''):
            response = self.get(f'offers/{self.org_offer.pk}/?days={bad}')
            self.assertEqual((response.status_code, list(response.json())), (400, ['days']), bad)

    def test_contacts_of_today_are_read_live(self):
        ContactEvent.objects.create(offer=self.org_offer, sender=self.buyer, message='Bonjour')
        body = self.get(f'offers/{self.org_offer.pk}/?days=7').json()
        self.assertEqual(body['totals']['contacts']['current'], 1)

    def test_organization_report_aggregates_offers_followers_and_top_offers(self):
        second = self.make_offer(
            seller_context_type='ORGANIZATION', seller_context_id=self.org.pk, created_by=self.owner, title='Seconde',
        )
        self.counter(self.org_offer, 1, views=2)
        self.counter(second, 1, views=9)
        Follow.objects.create(user_id=self.buyer.pk, context_type='ORGANIZATION', context_id=self.org.pk)
        body = self.get('context/?days=7', **self.headers).json()
        self.assertEqual(body['name'], 'Atelier Démo')
        self.assertEqual(body['totals']['views']['current'], 11)
        self.assertEqual(body['totals']['new_followers']['current'], 1)
        self.assertEqual(body['followers_total'], 1)
        self.assertEqual([o['title'] for o in body['top_offers']], ['Seconde', 'Offre de l atelier'])
        # Aucune identité de visiteur ou d'abonné dans la réponse (règle 10).
        self.assertNotIn(str(self.buyer.pk), str(body))
        self.assertNotIn('buyer@example.com', str(body))

    def test_personal_context_has_no_followers(self):
        body = self.get('context/', user=self.seller).json()
        self.assertEqual((body['context']['type'], body['followers_total']), ('USER', None))
        self.assertNotIn('new_followers', body['totals'])


class PermissionTests(StatsBase):
    def paths(self, promotion):
        return [
            f'offers/{self.org_offer.pk}/', f'offers/{self.org_offer.pk}/export/', f'promotions/{promotion.pk}/',
            f'promotions/{promotion.pk}/export/', 'context/', 'context/export/',
        ]

    def test_anonymous_is_refused(self):
        for path in self.paths(self.org_promotion()):
            self.assertEqual(self.client.get(f'{STATS}{path}').status_code, 401, path)

    def test_analyst_reads_member_does_not(self):
        promotion = self.org_promotion()
        analyst, member = self.member('ANALYST'), self.member('MEMBER')
        for path in self.paths(promotion):
            self.assertEqual(self.get(path, user=analyst, **self.headers).status_code, 200, path)
            response = self.get(path, user=member, **self.headers)
            self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'), path)

    def test_another_organization_cannot_read_anything(self):
        promotion = self.org_promotion()
        self.counter(self.org_offer, 0, views=50)
        rival, organization = self.other_organization()
        own = ctx_header('ORGANIZATION', organization.pk)
        for path in (f'offers/{self.org_offer.pk}/', f'offers/{self.org_offer.pk}/export/'):
            self.assertEqual(self.get(path, user=rival, **own).status_code, 403, path)
        for path in (f'promotions/{promotion.pk}/', f'promotions/{promotion.pk}/export/'):
            self.assertEqual(self.get(path, user=rival, **own).status_code, 404, path)
        # L'en-tête d'une organisation dont on n'est pas membre est refusé ; la sienne ne montre rien d'autrui.
        self.assertEqual(self.get('context/', user=rival, **self.headers).status_code, 403)
        body = self.get('context/', user=rival, **own).json()
        self.assertEqual((body['totals']['views']['current'], body['top_offers'], body['sponsored']['promotions']),
                         (0, [], []))

    def test_unknown_objects_are_404(self):
        unknown = '8f0f5a52-3c6e-4a49-9d44-0d8a3d5f1c11'
        self.assertEqual(self.get(f'offers/{unknown}/').status_code, 404)
        self.assertEqual(self.get(f'promotions/{unknown}/').status_code, 404)


@override_settings(CACHES=LOCMEM)
class SponsoredCountingTests(StatsBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        caches['shared'].clear()
        self.promotion = self.org_promotion()

    def token(self):
        return self.client.get(SPONSORED).json()['results'][0]['tracking_token']

    def send(self, event, tokens=None, ip='10.0.0.1'):
        response = self.client.post(
            EVENTS, {'type': event, 'tokens': tokens or [self.token()]}, format='json', REMOTE_ADDR=ip,
        )
        return response

    def totals(self):
        row = DailySponsoredCounter.objects.filter(promotion_id=self.promotion.pk).first()
        return (row.impressions, row.clicks) if row else (0, 0)

    def test_serving_alone_counts_nothing(self):
        self.token()
        self.assertEqual(self.totals(), (0, 0))

    def test_impressions_and_clicks_are_capped_per_address_and_set_no_cookie(self):
        token = self.token()
        for _ in range(10):
            response = self.send('impression', [token, token])
            self.send('click', [token])
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.cookies, {})
        self.assertEqual(self.totals(), (3, 1))  # plafonds par défaut
        self.send('impression', [token], ip='10.0.0.2')
        self.assertEqual(self.totals(), (4, 1))

    def test_caps_come_from_the_back_office(self):
        VisibilitySettings.objects.update_or_create(
            pk=VisibilitySettings.get_solo().pk, defaults={'sponsored_max_impressions_per_window': 1},
        )
        self.send('impression')
        self.send('impression')
        self.assertEqual(self.totals(), (1, 0))

    def test_click_without_impression_is_ignored(self):
        self.assertEqual(self.send('click').status_code, 204)
        self.assertEqual(self.totals(), (0, 0))

    def test_forged_token_and_inactive_promotion_are_not_counted(self):
        token = self.token()
        self.assertEqual(self.send('impression', [token + 'x', str(self.promotion.pk)]).status_code, 204)
        Promotion.objects.filter(pk=self.promotion.pk).update(status=Promotion.SUSPENDED)
        self.assertEqual(self.send('impression', [token]).status_code, 204)
        self.assertEqual(self.totals(), (0, 0))

    def test_invalid_bodies(self):
        for body in ({}, {'type': 'view', 'tokens': ['a']}, {'type': 'click', 'tokens': []},
                     {'type': 'click', 'tokens': 'a'}, {'type': 'click', 'tokens': ['a'] * 21}):
            self.assertEqual(self.client.post(EVENTS, body, format='json').status_code, 400, body)

    def test_promotion_report_and_offer_sponsored_block(self):
        self.send('impression')
        self.send('impression', ip='10.0.0.2')
        self.send('click')
        self.counter(self.org_offer, 1, views=7)  # avant le démarrage : période précédente
        self.counter(self.org_offer, 0, views=14)
        body = self.get(f'promotions/{self.promotion.pk}/').json()
        self.assertEqual(body['totals'], {'impressions': 2, 'clicks': 1, 'click_rate_percent': 50.0})
        self.assertEqual(body['period']['days'], 1)
        self.assertEqual(body['target_activity']['views'], {'current': 14, 'previous': 7, 'change_percent': 100.0})
        self.assertNotIn('price_paid', str(body))
        offer = self.get(f'offers/{self.org_offer.pk}/?days=7').json()
        self.assertEqual(offer['sponsored']['totals']['impressions']['current'], 2)
        self.assertEqual(offer['sponsored']['promotions'][0]['clicks'], 1)
        # Les affichages sponsorisés ne sont jamais additionnés aux vues (règle 5).
        self.assertEqual(offer['totals']['views']['current'], 21)

    def test_pending_promotion_has_an_empty_report(self):
        Promotion.objects.filter(pk=self.promotion.pk).update(
            status=Promotion.PENDING_PAYMENT, starts_at=None, ends_at=None)
        body = self.get(f'promotions/{self.promotion.pk}/').json()
        self.assertEqual((body['period'], body['series'], body['target_activity']), (None, [], None))
        self.assertEqual(self.get(f'promotions/{self.promotion.pk}/export/').status_code, 200)


class CsvExportTests(StatsBase):
    def rows(self, response):
        self.assertEqual(response.status_code, 200, response.content)
        text = response.content.decode('utf-8')
        self.assertTrue(text.startswith('﻿'))
        return list(csv.reader(io.StringIO(text[1:]), delimiter=';'))

    def test_export_has_one_line_per_day_and_is_audited(self):
        self.counter(self.org_offer, 0, views=5)
        response = self.get('context/export/?days=7', **self.headers)
        rows = self.rows(response)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment; filename="statistiques-context-', response['Content-Disposition'])
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0][:3], ['Date', 'Élément', 'Vues'])
        self.assertIn('Nouveaux abonnés', rows[0])
        self.assertEqual(rows[-1][:3], [self.today.isoformat(), 'Atelier Démo', '5'])
        self.assertTrue(AuditLog.objects.filter(action='STATS_EXPORTED', context_id=self.org.pk).exists())

    def test_formula_in_a_title_is_neutralised(self):
        self.org_offer.title = '=HYPERLINK("http://exemple.invalid";"ici")'
        self.org_offer.save(update_fields=['title'])
        rows = self.rows(self.get(f'offers/{self.org_offer.pk}/export/?days=7'))
        self.assertEqual(rows[1][1], "'" + self.org_offer.title)
        self.assertEqual(len(rows[1]), len(rows[0]))

    def test_plan_level_is_a_commercial_right_on_top_of_the_permission(self):
        VisibilitySettings.objects.update_or_create(
            pk=VisibilitySettings.get_solo().pk, defaults={'csv_export_min_level': 'STANDARD'},
        )
        response = self.get('context/export/', **self.headers)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'plan_required'))
        self.assertFalse(self.get('context/', **self.headers).json()['csv_export']['allowed'])
        # La permission passe avant le plan : un membre reçoit le refus de permission.
        denied = self.get('context/export/', user=self.member('MEMBER'), **self.headers)
        self.assertEqual(denied.json()['code'], 'DENY_PERMISSION')


class SafeCellTests(SimpleTestCase):
    def test_dangerous_beginnings(self):
        for value in ('=1+1', '+1', '-1', '@SUM(A1)', '  =1', '\t=1', '\r=1', '\n=1', '＝1'):
            self.assertTrue(reporting.safe_cell(value).startswith("'"), repr(value))

    def test_ordinary_values_are_untouched(self):
        self.assertEqual(reporting.safe_cell('Canapé = confort'), 'Canapé = confort')
        self.assertEqual(reporting.safe_cell('ligne\r\nsuite'), 'ligne  suite')
        self.assertEqual(reporting.safe_cell(-3), -3)

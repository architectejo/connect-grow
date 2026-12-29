"""Ciblage d'une promotion par commune (ECA-08-S2) : achat, unicité par ciblage, diffusion stricte (Q1), emplacement
en fin de liste courte (Q2). Règles 5, 7, 8 et 11."""
import uuid

from django.core.exceptions import ValidationError

from apps.catalog.models import City, Commune

from . import promotions_services as ps
from .models import Payment, Promotion, PromotionPackage
from .tests_promotion_credits import CreditBase
from .tests_promotions import PromotionBase


class CommuneFixtures:
    def make_places(self):
        self.gombe = self.commune  # commune de Kinshasa créée par la base
        self.limete = Commune.objects.create(city=self.city, name='Limete')
        self.other_city = City.objects.create(name='Lubumbashi')
        self.katuba = Commune.objects.create(city=self.other_city, name='Katuba')


class CommunePurchaseTests(CommuneFixtures, PromotionBase):
    def setUp(self):
        super().setUp()
        self.make_places()

    def test_the_commune_imposes_its_city(self):
        response = self.buy(commune_id=str(self.gombe.pk))
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual((response.json()['commune_id'], response.json()['city_id']),
                         (str(self.gombe.pk), str(self.city.pk)))
        promotion = Promotion.objects.get()
        self.assertEqual((promotion.commune_id, promotion.city_id), (self.gombe.pk, self.city.pk))

    def test_an_unknown_illegible_or_foreign_commune_is_refused_without_any_payment(self):
        cases = (
            {'commune_id': str(uuid.uuid4())},
            {'commune_id': 'gombe'},
            {'commune_id': str(self.gombe.pk), 'city_id': str(self.other_city.pk)},
        )
        for extra in cases:
            response = self.buy(**extra)
            self.assertEqual(response.status_code, 400, extra)
            self.assertIn('commune_id', response.json(), extra)
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (0, 0))

    def test_replaying_a_key_returns_the_same_promotion_and_another_commune_conflicts(self):
        first = self.buy(key='commune-key-0001', commune_id=str(self.gombe.pk))
        again = self.buy(key='commune-key-0001', commune_id=str(self.gombe.pk))
        explicit = self.buy(key='commune-key-0001', commune_id=str(self.gombe.pk), city_id=str(self.city.pk))
        self.assertEqual((first.status_code, again.status_code, explicit.status_code), (201, 200, 200))
        self.assertEqual({first.json()['id'], again.json()['id'], explicit.json()['id']}, {first.json()['id']})
        for extra in ({'commune_id': str(self.limete.pk)}, {'city_id': str(self.city.pk)}, {}):
            conflict = self.buy(key='commune-key-0001', **extra)
            self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'idempotency_conflict'), extra)
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (1, 1))

    def test_one_open_promotion_per_target_and_targeting(self):
        self.assertEqual(self.buy(commune_id=str(self.gombe.pk)).status_code, 201)
        self.assertEqual(self.buy(commune_id=str(self.gombe.pk)).json()['code'], 'promotion_already_open')
        # Une autre commune, ou la ville entière, sont d'autres ciblages.
        self.assertEqual(self.buy(commune_id=str(self.limete.pk)).status_code, 201)
        self.assertEqual(self.buy(city_id=str(self.city.pk)).status_code, 201)

    def test_the_package_duration_is_at_least_one_day(self):
        package = PromotionPackage.objects.get(code='BOOST_24H_DEMO')
        package.full_clean()
        package.duration_days = 0
        with self.assertRaises(ValidationError) as refused:
            package.full_clean()
        self.assertIn('duration_days', refused.exception.message_dict)


class CommuneDeliveryTests(CommuneFixtures, PromotionBase):
    def setUp(self):
        super().setUp()
        self.make_places()

    def served(self, **params):
        return [s['promotion_id'] for s in self.sponsored(**params)['results']]

    def test_a_commune_promotion_is_served_only_when_that_commune_is_browsed(self):
        promotion = str(self.active_promotion(commune_id=str(self.gombe.pk)).pk)
        self.assertEqual(self.served(commune=str(self.gombe.pk)), [promotion])
        self.assertEqual(self.served(commune=str(self.gombe.pk), city=str(self.city.pk)), [promotion])
        self.assertEqual(self.served(), [])  # Q1 : sans filtre commune, jamais
        self.assertEqual(self.served(city=str(self.city.pk)), [])
        self.assertEqual(self.served(commune=str(self.limete.pk)), [])

    def test_browsing_a_commune_keeps_wider_targets_but_never_another_city(self):
        offers = [self.make_offer(owner=self.owner, title=f'Offre promue numéro {i}') for i in range(3)]
        everywhere = str(self.active_promotion().pk)
        same_city = str(self.active_promotion(offer=offers[0], city_id=str(self.city.pk)).pk)
        self.active_promotion(offer=offers[1], city_id=str(self.other_city.pk))
        self.active_promotion(offer=offers[2], commune_id=str(self.katuba.pk))
        self.assertEqual(sorted(self.served(commune=str(self.gombe.pk))), sorted([everywhere, same_city]))

    def test_an_incoherent_or_illegible_filter_serves_nothing(self):
        self.active_promotion()
        for params in ({'commune': 'gombe'}, {'commune': str(uuid.uuid4())},
                       {'commune': str(self.gombe.pk), 'city': str(self.other_city.pk)}):
            self.assertEqual(self.served(**params), [], params)

    def test_a_short_list_receives_one_slot_at_its_end(self):
        organic = ['a', 'b', 'c', 'd']
        sponsored = [{'n': 1}, {'n': 2}]
        for size in range(1, 5):
            self.assertEqual(ps.merge_sponsored(organic[:size], sponsored, every_n=5), organic[:size] + [{'n': 1}])
        self.assertEqual(ps.merge_sponsored([], sponsored, every_n=5), [])
        self.assertEqual(ps.merge_sponsored(organic, [], every_n=5), organic)


class CommuneCreditTests(CommuneFixtures, CreditBase):
    def setUp(self):
        super().setUp()
        self.make_places()

    def test_a_credit_funded_promotion_keeps_the_commune_targeting(self):
        self.pay_and_activate()
        response = self.promote(commune_id=str(self.gombe.pk))
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['commune_id'], str(self.gombe.pk))
        self.assertEqual(ps.sponsored_slots(), [])
        self.assertEqual(len(ps.sponsored_slots(commune_id=self.gombe.pk)), 1)
        self.assertEqual(Payment.objects.filter(purpose_type='promotion').count(), 0)

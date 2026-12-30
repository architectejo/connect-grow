"""Ciblage d'une promotion par commune (ECA-08-S2) : achat, unicité par ciblage, diffusion stricte (Q1), emplacement
en fin de liste courte (Q2). Règles 5, 7, 8 et 11."""
import uuid

from django.core.exceptions import ValidationError

from apps.catalog.models import Category, City, Commune
from apps.identity.models import OrganizationCategory
from apps.marketplace.models import Offer
from apps.platform_core.testing import dispatch_outbox_now

from . import promotions_services as ps
from .models import FakeProviderEntry, Payment, Promotion, PromotionCreditUse, PromotionPackage
from .tests_promotion_credits import CreditBase
from .tests_promotions import PromotionBase
from .tests_support import ctx_header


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
        Offer.objects.filter(pk__in=[offers[1].pk, offers[2].pk]).update(commune_id=self.katuba.pk)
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


class TargetMatchingTests(CommuneFixtures, PromotionBase):
    """La cible doit correspondre à la ville et à la catégorie consultées (CDC §3.5)."""

    def setUp(self):
        super().setUp()
        self.make_places()
        self.other_category = Category.objects.create(name='Mode', slug='mode-ciblage')

    def served(self, **params):
        return [s['target_id'] for s in self.sponsored(**params)['results']]

    def test_an_offer_outside_the_browsed_city_or_category_is_not_served(self):
        self.active_promotion()  # sans ciblage : l'offre est à Gombe (Kinshasa)
        offer = [str(self.offer.pk)]
        self.assertEqual(self.served(city=str(self.city.pk)), offer)
        self.assertEqual(self.served(category=str(self.category.pk)), offer)
        self.assertEqual(self.served(city=str(self.other_city.pk)), [])
        self.assertEqual(self.served(commune=str(self.katuba.pk)), [])  # la commune consultée vaut sa ville
        self.assertEqual(self.served(category=str(self.other_category.pk)), [])

    def test_the_commune_of_the_offer_is_never_compared(self):
        self.active_promotion()  # offre à Gombe, promotion non ciblée
        self.assertEqual(self.served(commune=str(self.limete.pk)), [str(self.offer.pk)])

    def test_a_target_moved_after_the_purchase_is_no_longer_served_in_the_bought_city(self):
        self.active_promotion(city_id=str(self.city.pk))
        Offer.objects.filter(pk=self.offer.pk).update(commune_id=self.katuba.pk)
        self.assertEqual(self.served(city=str(self.city.pk)), [])
        self.assertEqual(self.served(city=str(self.other_city.pk)), [])

    def test_an_organization_matches_by_its_profile_city_and_any_of_its_categories(self):
        self.org.city_id = self.city.pk
        self.org.save(update_fields=['city_id'])
        for category in (self.category, self.other_category):
            OrganizationCategory.objects.create(organization=self.org, category_id=category.pk)
        response = self.buy(target_type='ORGANIZATION', target_id=self.org.pk,
                            headers=ctx_header('ORGANIZATION', self.org.pk))
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        org = [str(self.org.pk)]
        for params in ({'city': str(self.city.pk)}, {'category': str(self.category.pk)},
                       {'category': str(self.other_category.pk)}, {'commune': str(self.limete.pk)}):
            self.assertEqual(self.served(**params), org, params)
        self.assertEqual(self.served(city=str(self.other_city.pk)), [])
        third = Category.objects.create(name='Autre', slug='autre-ciblage')
        self.assertEqual(self.served(category=str(third.pk)), [])

    def test_an_organization_without_city_nor_category_appears_only_without_these_filters(self):
        self.buy(target_type='ORGANIZATION', target_id=self.org.pk, headers=ctx_header('ORGANIZATION', self.org.pk))
        self.deliver_all()
        self.assertEqual(self.served(), [str(self.org.pk)])
        self.assertEqual(self.served(city=str(self.city.pk)), [])
        self.assertEqual(self.served(category=str(self.category.pk)), [])

    def test_a_well_formed_unknown_city_or_category_serves_nothing(self):
        self.active_promotion()
        for params in ({'city': str(uuid.uuid4())}, {'category': str(uuid.uuid4())}):
            self.assertEqual(self.served(**params), [], params)


class UnreachableTargetingTests(CommuneFixtures, PromotionBase):
    """Un ciblage que la diffusion ne servirait jamais est refusé à l'achat : rien n'est créé ni débité."""

    def setUp(self):
        super().setUp()
        self.make_places()
        self.other_category = Category.objects.create(name='Mode', slug='mode-refus')

    def buy_org(self, **extra):
        return self.buy(target_type='ORGANIZATION', target_id=self.org.pk,
                        headers=ctx_header('ORGANIZATION', self.org.pk), **extra)

    def assert_refused(self, response, label):
        self.assertEqual((response.status_code, response.json().get('code')), (400, 'targeting_unreachable'), label)
        self.assertEqual((Promotion.objects.count(), Payment.objects.count(), FakeProviderEntry.objects.count()),
                         (0, 0, 0), label)

    def test_another_city_category_or_commune_of_another_city_is_refused(self):
        for extra in ({'city_id': str(self.other_city.pk)}, {'commune_id': str(self.katuba.pk)},
                      {'category_id': str(self.other_category.pk)}):
            self.assert_refused(self.buy(**extra), extra)

    def test_another_commune_of_the_same_city_is_allowed(self):
        response = self.buy(commune_id=str(self.limete.pk), category_id=str(self.category.pk))
        self.assertEqual(response.status_code, 201, response.content)

    def test_an_organization_without_the_data_cannot_be_targeted_on_it(self):
        for extra in ({'city_id': str(self.city.pk)}, {'commune_id': str(self.gombe.pk)},
                      {'category_id': str(self.category.pk)}):
            self.assert_refused(self.buy_org(**extra), extra)
        self.assertEqual(self.buy_org().status_code, 201)

    def test_an_organization_with_a_commune_only_takes_its_city(self):
        self.org.commune_id = self.gombe.pk
        self.org.save(update_fields=['commune_id'])
        response = self.buy_org(city_id=str(self.city.pk))
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        self.assertEqual([s['target_id'] for s in self.sponsored(city=str(self.city.pk))['results']], [str(self.org.pk)])


class CreditUnreachableTargetingTests(CommuneFixtures, CreditBase):
    def setUp(self):
        super().setUp()
        self.make_places()

    def test_a_refused_targeting_consumes_no_credit(self):
        self.pay_and_activate()
        before = (self.credits(), Payment.objects.count())
        response = self.promote(city_id=str(self.other_city.pk))
        self.assertEqual((response.status_code, response.json().get('code')), (400, 'targeting_unreachable'))
        self.assertEqual((self.credits(), Payment.objects.count()), before)
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (0, 0))


class CommuneLateConfirmationTests(CommuneFixtures, PromotionBase):
    """Échec, rachat de la même offre, puis succès tardif du premier paiement : le ciblage décide."""

    def setUp(self):
        super().setUp()
        self.make_places()

    def late_success_after_buying(self, **second_targeting):
        response = self.buy(commune_id=str(self.gombe.pk), last4='0004')
        payment = Payment.objects.get()
        self.webhook(self.event_body(payment, kind='payment.failed'))
        dispatch_outbox_now()
        first = Promotion.objects.get(pk=response.json()['id'])
        self.assertEqual(first.status, Promotion.CANCELLED)
        self.assertEqual(self.buy(**second_targeting).status_code, 201)
        self.deliver_all()
        payment.refresh_from_db()
        self.webhook(self.event_body(payment, event_id='evt_late_commune'))
        dispatch_outbox_now()
        first.refresh_from_db()
        return first

    def test_the_same_commune_keeps_the_late_payment_out(self):
        first = self.late_success_after_buying(commune_id=str(self.gombe.pk))
        self.assertEqual((first.status, first.status_reason), (Promotion.CANCELLED, 'target_already_promoted'))

    def test_another_commune_lets_the_late_payment_activate(self):
        first = self.late_success_after_buying(commune_id=str(self.limete.pk))
        self.assertEqual((first.status, first.status_reason), (Promotion.ACTIVE, ''))

    def test_the_whole_city_lets_the_late_payment_activate(self):
        first = self.late_success_after_buying(city_id=str(self.city.pk))
        self.assertEqual((first.status, first.status_reason), (Promotion.ACTIVE, ''))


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

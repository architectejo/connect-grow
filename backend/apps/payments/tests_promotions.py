"""Promotions « Sponsorisé » (L1-13) : active seulement après paiement confirmé, expire, suspension journalisée, 1 sur 5,
séparée du classement organique, ciblage ville/catégorie, prix et réglages en base."""
import io
import random
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.utils import timezone

from apps.catalog.models import Category, City, Commune
from apps.common.exception_handler import CodedAPIException
from apps.identity.models import User
from apps.marketplace.models import Offer
from apps.moderation.models import AuditLog
from apps.platform_core.models import OutboxDelivery
from apps.platform_core.testing import dispatch_outbox_now

from . import promotions_services as ps, services
from .models import FakeProviderEntry, Payment, Promotion, PromotionPackage, PromotionPackagePrice, PromotionsSettings
from .providers.fake import deliver_entry
from .tests_support import PaymentsBase, ctx_header, fake_provider, msisdn

PROMOTIONS = '/api/v1/promotions/'
SPONSORED = '/api/v1/promotions/sponsored/'


@fake_provider
class PromotionBase(PaymentsBase):
    def setUp(self):
        super().setUp()
        self.offer = self.make_offer(owner=self.owner)

    def buy(self, target_id=None, target_type='OFFER', package='BOOST_7_DEMO', currency='USD', last4='0001', key=None,
            user=None, headers=None, **extra):
        body = {'target_type': target_type, 'target_id': str(target_id or self.offer.pk), 'package_code': package,
                'currency': currency, 'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}}
        body.update(extra)
        return self.client_for(user or self.owner).post(
            PROMOTIONS, body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key(), **(headers or {}))

    def active_promotion(self, offer=None, **extra):
        response = self.buy(target_id=(offer or self.offer).pk, **extra)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        return Promotion.objects.get(pk=response.json()['id'])

    def sponsored(self, **params):
        return self.client.get(SPONSORED, params).json()


class PurchaseAndActivationTests(PromotionBase):
    def test_a_promotion_is_active_only_after_the_signed_confirmation(self):
        response = self.buy()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual((body['status'], body['payment']['status'], body['price_paid']), ('PENDING_PAYMENT', 'PENDING', '3.00'))
        self.assertIsNone(body['starts_at'])
        self.assertEqual(self.sponsored()['results'], [])  # jamais servie avant le paiement
        self.deliver_all()
        promotion = Promotion.objects.get()
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        self.assertEqual(promotion.ends_at - promotion.starts_at, timedelta(days=7))
        self.assertEqual(len(self.sponsored()['results']), 1)
        read = self.client_for(self.owner).get(f'{PROMOTIONS}{promotion.pk}/').json()
        self.assertEqual((read['status'], read['payment']['status']), ('ACTIVE', 'SUCCESSFUL'))

    def test_failed_payment_cancels_the_promotion(self):
        self.buy(last4='0002')
        self.deliver_all()
        promotion = Promotion.objects.get()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.CANCELLED, 'payment_closed'))
        self.assertEqual(self.sponsored()['results'], [])

    def test_amount_comes_from_the_database_and_is_never_accepted_from_the_client(self):
        response = self.buy(amount='0.01')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'amount_not_accepted'))
        PromotionPackagePrice.objects.filter(package__code='BOOST_7_DEMO', currency='USD').update(amount=Decimal('4.20'))
        self.assertEqual(self.buy().json()['price_paid'], '4.20')
        packages = {p['code']: p for p in self.client.get(f'{PROMOTIONS}packages/').json()['results']}
        self.assertIn({'currency': 'USD', 'amount': '4.20'}, packages['BOOST_7_DEMO']['prices'])
        self.assertEqual(packages['BOOST_30_DEMO']['duration_days'], 30)

    def test_replay_is_idempotent(self):
        key = self.key()
        first = self.buy(key=key)
        second = self.buy(key=key)
        self.assertEqual((first.status_code, second.status_code, second['Idempotent-Replayed']), (201, 200, 'true'))
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (1, 1))
        self.assertEqual(self.buy(key=key, package='BOOST_30_DEMO').json()['code'], 'idempotency_conflict')
        self.assertEqual(self.client_for(self.owner).post(
            PROMOTIONS, {}, format='json').json()['code'], 'idempotency_key_required')

    def test_a_second_open_promotion_for_the_same_target_is_refused(self):
        first = self.buy()
        second = self.buy()
        self.assertEqual((second.status_code, second.json()['code']), (409, 'promotion_already_open'))
        self.assertEqual(second.json()['promotion_id'], first.json()['id'])

    def test_only_the_owner_context_can_promote_an_offer(self):
        response = self.buy(user=self.seller)  # l'offre appartient à `owner`
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Promotion.objects.count(), 0)

    def test_a_paused_offer_cannot_be_promoted(self):
        Offer.objects.filter(pk=self.offer.pk).update(is_active=False, status=Offer.STATUS_PAUSED)
        response = self.buy()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'target_not_promotable'))
        self.assertEqual(Payment.objects.count(), 0)

    def test_organization_target_and_role_matrix(self):
        headers = ctx_header('ORGANIZATION', self.org.pk)
        editor = self.member('EDITOR')
        refused = self.buy(target_id=self.org.pk, target_type='ORGANIZATION', user=editor, headers=headers)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'DENY_PERMISSION'))
        ok = self.buy(target_id=self.org.pk, target_type='ORGANIZATION', headers=headers)
        self.assertEqual(ok.status_code, 201, ok.content)
        self.deliver_all()
        slot = self.sponsored()['results'][0]
        self.assertEqual((slot['target_type'], slot['name'], slot['label'], slot['sponsored']),
                         ('ORGANIZATION', 'Atelier Démo', 'Sponsorisé', True))
        # Une organisation ne peut promouvoir qu'elle-même.
        other = self.buy(target_id=self.seller.pk, target_type='ORGANIZATION', headers=headers)
        self.assertEqual(other.status_code, 404)

    def test_offer_of_the_organization_through_the_organization_context(self):
        org_offer = self.make_offer(seller_context_type='ORGANIZATION', seller_context_id=self.org.pk, created_by=self.owner)
        headers = ctx_header('ORGANIZATION', self.org.pk)
        self.assertEqual(self.buy(target_id=org_offer.pk, headers=headers).status_code, 201)
        self.assertEqual(self.buy(target_id=org_offer.pk).status_code, 404)  # contexte personnel : pas le propriétaire

    def test_unknown_package_currency_city_and_disabled_switches(self):
        self.assertEqual(self.buy(package='NOPE').json()['code'], 'package_not_found')
        PromotionPackagePrice.objects.filter(package__code='BOOST_7_DEMO', currency='CDF').delete()
        self.assertEqual(self.buy(currency='CDF').json()['code'], 'package_not_purchasable')
        self.assertEqual(self.buy(city_id='00000000-0000-0000-0000-000000000009').status_code, 400)
        PromotionsSettings.objects.filter(pk=PromotionsSettings.SINGLETON_ID).update(promotions_enabled=False)
        self.assertEqual(self.buy().json()['code'], 'payments_disabled')
        self.assertEqual(Payment.objects.count(), 0)

    def test_my_promotions_list_is_scoped_to_the_context(self):
        self.buy()
        mine = self.client_for(self.owner).get(PROMOTIONS).json()
        self.assertEqual(mine['count'], 1)
        self.assertEqual(self.client_for(self.seller).get(PROMOTIONS).json()['count'], 0)
        self.assertEqual(self.client_for(self.seller).get(f"{PROMOTIONS}{mine['results'][0]['id']}/").status_code, 404)
        self.assertEqual(self.client.get(PROMOTIONS).status_code, 401)


class ExpirySuspensionTests(PromotionBase):
    def staff(self, email='mod@example.com'):
        return User.objects.create_superuser(email=email, password='x', full_name='Modération')

    def test_expires_at_the_end_of_the_period(self):
        promotion = self.active_promotion()
        Promotion.objects.filter(pk=promotion.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.sponsored()['results'], [])  # déjà non servie à l'échéance, même avant le cron
        self.assertEqual(ps.expire_promotions(), 1)
        promotion.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason), (Promotion.EXPIRED, 'period_elapsed'))
        self.assertEqual(ps.expire_promotions(), 0)  # relançable

    def test_expire_command(self):
        from django.core.management import call_command
        promotion = self.active_promotion()
        Promotion.objects.filter(pk=promotion.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        call_command('expire_promotions', stdout=io.StringIO())
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.EXPIRED)

    def test_staff_suspension_is_audited_and_stops_serving(self):
        promotion = self.active_promotion()
        staff = self.staff()
        response = self.client_for(staff).post(f'{PROMOTIONS}staff/{promotion.pk}/suspend/', {'reason_code': 'non_compliant'}, format='json')
        self.assertEqual((response.status_code, response.json()['status']), (200, 'SUSPENDED'))
        entry = AuditLog.objects.get(action='PROMOTION_SUSPENDED')
        self.assertEqual((entry.actor_id, entry.target_id, entry.context_id), (staff.pk, promotion.pk, self.owner.pk))
        self.assertIn('non_compliant', entry.details)
        self.assertEqual(self.sponsored()['results'], [])
        again = self.client_for(staff).post(f'{PROMOTIONS}staff/{promotion.pk}/suspend/', {}, format='json')
        self.assertEqual((again.status_code, again.json()['code']), (409, 'promotion_not_suspendable'))
        back = self.client_for(staff).post(f'{PROMOTIONS}staff/{promotion.pk}/reinstate/')
        self.assertEqual(back.json()['status'], 'ACTIVE')
        self.assertTrue(AuditLog.objects.filter(action='PROMOTION_REINSTATED').exists())
        self.assertEqual(len(self.sponsored()['results']), 1)

    def test_a_regular_user_cannot_suspend(self):
        promotion = self.active_promotion()
        for user in (self.owner, self.seller):
            response = self.client_for(user).post(f'{PROMOTIONS}staff/{promotion.pk}/suspend/', {}, format='json')
            self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
        self.assertEqual(self.client_for(self.owner).get(f'{PROMOTIONS}staff/').status_code, 403)
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.ACTIVE)
        self.assertFalse(AuditLog.objects.filter(action='PROMOTION_SUSPENDED').exists())

    def test_staff_list(self):
        self.active_promotion()
        self.assertEqual(self.client_for(self.staff()).get(f'{PROMOTIONS}staff/?status=ACTIVE').json()['count'], 1)

    def test_a_suspended_promotion_cannot_be_reinstated_after_its_end(self):
        promotion = self.active_promotion()
        staff = self.staff()
        ps.suspend_promotion(promotion.pk, staff, 'x')
        Promotion.objects.filter(pk=promotion.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(ps.CodedAPIException):
            ps.reinstate_promotion(promotion.pk, staff)

    def test_full_refund_suspends_but_the_payment_stays_successful(self):
        from . import services
        promotion = self.active_promotion()
        payment = Payment.objects.get()
        refund = services.request_refund(payment.pk, '3.00', 'goodwill', source='SYSTEM', requested_by_id=self.owner.pk,
                                         idempotency_key='promo-refund-0001')
        from .providers.fake import deliver_entry
        from apps.platform_core.testing import dispatch_outbox_now
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        dispatch_outbox_now()
        promotion.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((promotion.status, promotion.status_reason, payment.status), (Promotion.SUSPENDED, 'refunded', 'SUCCESSFUL'))

    def test_event_replay_has_no_second_effect(self):
        from apps.platform_core.models import OutboxEvent
        promotion = self.active_promotion()
        ends_at = promotion.ends_at
        ps.on_payment_succeeded(OutboxEvent.objects.get(event_type='payments.payment_succeeded').payload)
        promotion.refresh_from_db()
        self.assertEqual(promotion.ends_at, ends_at)  # la période ne repart pas


class SponsoredSlotsTests(PromotionBase):
    def test_slots_are_labelled_separate_and_public(self):
        self.active_promotion()
        body = self.sponsored()
        self.assertEqual(body['label'], 'Sponsorisé')
        self.assertEqual(body['every_n'], 5)
        slot = body['results'][0]
        self.assertEqual((slot['sponsored'], slot['label'], slot['target_type'], slot['target_id']),
                         (True, 'Sponsorisé', 'OFFER', str(self.offer.pk)))
        self.assertEqual(slot['title'], self.offer.title)
        self.assertNotIn('visibility_score', slot)
        self.assertNotIn('email', str(slot))

    def test_city_and_category_targeting(self):
        other_city = City.objects.create(name='Lubumbashi')
        other_cat = Category.objects.create(name='Mode', slug='mode')
        targeted = self.active_promotion(city_id=str(self.city.pk), category_id=str(self.category.pk))
        self.assertEqual(len(self.sponsored(city=str(self.city.pk), category=str(self.category.pk))['results']), 1)
        self.assertEqual(self.sponsored(city=str(other_city.pk))['results'], [])
        self.assertEqual(self.sponsored(category=str(other_cat.pk))['results'], [])
        self.assertEqual(len(self.sponsored()['results']), 1)  # sans filtre : tout ciblage
        other_offer = self.make_offer(owner=self.owner, title='Une autre offre à promouvoir',
                                      commune_id=Commune.objects.create(city=other_city, name='Katuba').pk)
        self.active_promotion(offer=other_offer)  # sans ciblage : partout où l'offre correspond
        self.assertEqual([r['target_id'] for r in self.sponsored(city=str(other_city.pk))['results']],
                         [str(other_offer.pk)])
        self.assertTrue(targeted.pk)

    def test_unavailable_targets_are_never_served(self):
        self.active_promotion()
        for changes in ({'is_active': False}, {'is_deleted': True}, {'seller_is_public': False}):
            with self.subTest(changes=changes):
                Offer.objects.filter(pk=self.offer.pk).update(**changes)
                self.assertEqual(self.sponsored()['results'], [])
                Offer.objects.filter(pk=self.offer.pk).update(is_active=True, is_deleted=False, seller_is_public=True)
        self.assertEqual(len(self.sponsored()['results']), 1)

    def test_exclude_and_limit_and_cap(self):
        offers = [self.offer] + [self.make_offer(owner=self.owner, title=f'Offre promue numéro {i}') for i in range(5)]
        for offer in offers:
            self.active_promotion(offer=offer)
        self.assertEqual(len(self.sponsored(limit=2)['results']), 2)
        self.assertEqual(len(self.sponsored()['results']), 4)  # plafond `max_sponsored_per_page` (réglage)
        results = self.sponsored(exclude=str(self.offer.pk))['results']
        self.assertNotIn(str(self.offer.pk), [r['target_id'] for r in results])

    def test_same_target_twice_is_served_once(self):
        self.active_promotion()
        self.active_promotion(city_id=str(self.city.pk))  # deux promotions actives, même offre
        self.assertEqual(len(self.sponsored()['results']), 1)

    def test_one_in_five_interleaving_never_reorders_organic_results(self):
        organic = [f'organic-{i}' for i in range(12)]
        sponsored = [{'sponsored': True, 'n': i} for i in range(5)]
        merged = ps.merge_sponsored(organic, sponsored, every_n=5)
        self.assertEqual([x for x in merged if not isinstance(x, dict)], organic)  # ordre organique intact
        positions = [i for i, x in enumerate(merged) if isinstance(x, dict)]
        self.assertEqual(positions, [5, 11])  # un après le 5e, un après le 10e : au plus 1 sur 5
        self.assertLessEqual(len(positions), len(organic) // 5)
        self.assertEqual(ps.merge_sponsored(organic[:4], sponsored, every_n=5), organic[:4] + sponsored[:1])  # moins de 5 : un, en fin
        self.assertEqual(ps.merge_sponsored(organic, [], every_n=5), organic)

    def test_the_interleaving_ratio_is_a_setting(self):
        self.assertEqual(ps.merge_sponsored(list('abcde'), [{'s': 1}]), ['a', 'b', 'c', 'd', 'e', {'s': 1}])  # défaut : 5
        PromotionsSettings.objects.filter(pk=PromotionsSettings.SINGLETON_ID).update(sponsored_every_n=3)
        merged = ps.merge_sponsored(list('abcdef'), [{'s': 1}, {'s': 2}])
        self.assertEqual([i for i, x in enumerate(merged) if isinstance(x, dict)], [3, 7])
        self.assertEqual(self.client.get(SPONSORED).json()['every_n'], 3)

    def test_rotation_is_fair_and_deterministic_with_a_seed(self):
        offers = [self.offer] + [self.make_offer(owner=self.owner, title=f'Offre promue numéro {i}') for i in range(3)]
        for offer in offers:
            self.active_promotion(offer=offer)
        first = [s['target_id'] for s in ps.sponsored_slots(limit=4, rng=random.Random(7))]
        again = [s['target_id'] for s in ps.sponsored_slots(limit=4, rng=random.Random(7))]
        self.assertEqual(first, again)
        self.assertEqual(len(set(first)), 4)

    def test_the_organic_ranking_is_not_modified_by_a_promotion(self):
        rivals = [self.make_offer(owner=self.seller, title=f'Offre organique numéro {i}', price=10 + i) for i in range(4)]
        before = list(self.client.get('/api/v1/marketplace/posts/').json()['results'] if 'results' in self.client.get('/api/v1/marketplace/posts/').json()
                      else self.client.get('/api/v1/marketplace/posts/').json())
        scores_before = dict(Offer.objects.values_list('pk', 'visibility_score'))
        self.active_promotion()
        scores_after = dict(Offer.objects.values_list('pk', 'visibility_score'))
        self.assertEqual(scores_before, scores_after)  # aucun effet sur le score organique
        raw = self.client.get('/api/v1/marketplace/posts/').json()
        after = list(raw['results'] if 'results' in raw else raw)
        self.assertEqual([o['id'] for o in before], [o['id'] for o in after])  # même liste, même ordre
        self.assertFalse(any(o.get('is_sponsored') for o in after))  # la liste organique ne porte aucun résultat sponsorisé
        self.assertTrue(rivals)

    def test_sponsored_endpoint_is_anonymous_and_not_cached(self):
        response = self.client.get(SPONSORED)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertEqual(self.client.get(f'{PROMOTIONS}packages/').status_code, 200)


class RefundBeforeActivationTests(PromotionBase):
    """ECA-03-R2 : remboursement total traité avant la confirmation de paiement (désordre de l'outbox)."""

    def test_a_promotion_refunded_before_its_activation_is_never_served(self):
        response = self.buy()
        self.assertEqual(response.status_code, 201, response.content)
        for entry in FakeProviderEntry.objects.all():
            deliver_entry(entry)
        activation = OutboxDelivery.objects.filter(handler='payments.activate_promotion_on_payment')
        activation.update(next_attempt_at=timezone.now() + timedelta(hours=1))  # reprise tardive
        dispatch_outbox_now()
        promotion = Promotion.objects.get(pk=response.json()['id'])
        refund = services.request_refund(
            promotion.payment_id, str(promotion.price_paid), 'goodwill', source='SYSTEM',
            requested_by_id=self.owner.pk, idempotency_key='early-refund-0001')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        dispatch_outbox_now()
        promotion.refresh_from_db()
        self.assertEqual(promotion.status, Promotion.PENDING_PAYMENT)

        activation.update(next_attempt_at=timezone.now())
        dispatch_outbox_now()
        promotion.refresh_from_db()
        self.assertEqual(
            (promotion.status, promotion.status_reason, promotion.starts_at, promotion.ends_at),
            ('SUSPENDED', 'refunded', None, None))
        self.assertEqual(self.sponsored()['results'], [])
        self.assertEqual(AuditLog.objects.filter(action='PROMOTION_SUSPENDED', target_id=promotion.pk).count(), 1)
        self.assertFalse(AuditLog.objects.filter(action='PROMOTION_ACTIVATED', target_id=promotion.pk).exists())
        staff = User.objects.create_user(email='staff-r2@example.com', password='x', full_name='Personnel', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='change_promotion'))
        with self.assertRaises(CodedAPIException) as caught:
            ps.reinstate_promotion(promotion.pk, User.objects.get(pk=staff.pk))
        self.assertEqual(caught.exception.get_codes(), 'promotion_not_reinstatable')
        again = self.buy()  # la cible n'est pas bloquée par une promotion jamais diffusée
        self.assertEqual(again.status_code, 201, again.content)

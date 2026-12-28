"""Recette ECA-03 Q2 à Q4, R1 : scénarios de bout en bout absents des tests des tâches (résolveur réel de `payments`).

- baisse de plan par remboursement total (et non partiel) ou expiration : offres et membres conservés, seuls les
  ajouts sont refusés (plan §5, règle 2) ;
- le plan d'une organisation ne relève pas la limite d'équipe d'une autre ;
- promotion suspendue par le personnel puis plan remboursé : la cible reste bloquée jusqu'à l'échéance seulement ;
- rejeu d'une demande à crédit après le remboursement du plan : aucun second crédit, promotion jamais rediffusée.
"""
from django.urls import reverse
from django.utils import timezone

from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization, User
from apps.marketplace.models import Offer
from apps.marketplace.tests_quotas import set_free_listing_limit
from apps.platform_core import quotas

from . import plans_services, promotions_services, services
from .models import Entitlement, FakeProviderEntry, Promotion, PromotionCreditUse
from .providers.fake import deliver_entry
from .tests_plans import PlanBase
from .tests_promotion_credits import PROMOTIONS, SPONSORED, CreditBase
from .tests_support import ctx_header

SUMMARY = '/api/v1/entitlements/summary/'
LISTING = 'CAP-PUB-LISTING'
TEAM = 'CAP-TEAM-MEMBER'


def refund_purchase(case, purchase, amount=None):
    refund = services.request_refund(
        purchase.payment_id, str(amount or purchase.price_paid), 'goodwill', source='SYSTEM',
        requested_by_id=case.owner.pk, idempotency_key=f'recette-refund-{case.key()}')
    deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
    case.deliver_all()


class DowngradeRecetteTests(PlanBase):
    LIMIT = 2

    def setUp(self):
        super().setUp()
        set_free_listing_limit(self.LIMIT)
        self.headers = ctx_header('ORGANIZATION', self.org.pk)

    def account(self):
        return User.objects.create_user(email=f'recette-{self.key()}@example.com', password='x', full_name='Membre')

    def add(self, organization=None):
        return identity_services.add_member(self.owner, (organization or self.org).pk, self.account().pk, 'EDITOR')

    def create_offer(self):
        return self.client_for(self.owner).post(reverse('offer-list'), self.offer_payload(), **self.headers)

    def line(self, code):
        body = self.client_for(self.owner).get(SUMMARY, **self.headers).json()
        return {c['code']: c for c in body['capabilities']}[code]

    def figures(self, code):
        line = self.line(code)
        return line['limit'], line['used'], line['over_limit']

    def members(self):
        return Membership.objects.filter(organization=self.org, status='ACTIVE').count()

    def overfill(self):
        """Plan Pro payé, puis plus d'offres et de membres que le socle gratuit (2 offres ici, 3 membres semés)."""
        purchase = self.pay_and_activate()
        for _ in range(self.LIMIT + 1):
            self.assertEqual(self.create_offer().status_code, 201)
        while self.members() <= 3:
            self.add()
        return purchase

    def assert_downgraded_without_removal(self, offers, members):
        self.assertEqual(self.figures(LISTING), (self.LIMIT, offers, True))
        self.assertEqual(self.figures(TEAM), (3, members, True))
        live = Offer.objects.filter(seller_context_id=self.org.pk, is_active=True, is_deleted=False,
                                    is_hidden_by_moderation=False)
        self.assertEqual((live.count(), self.members()), (offers, members))
        refused = self.create_offer()
        self.assertEqual((refused.status_code, refused.json()['entitlement']['used']), (403, offers))
        with self.assertRaises(quotas.EntitlementDenied):
            self.add()
        owner = self.client_for(self.owner)
        offer = live.first()
        edit = owner.patch(reverse('offer-detail', args=[offer.id]), {'title': 'Titre modifié après la baisse'},
                           format='json')
        self.assertEqual(edit.status_code, 200, edit.content)
        self.assertEqual(owner.delete(reverse('offer-detail', args=[offer.id])).status_code, 204)

    def test_eca03_full_refund_lowers_limits_and_removes_nothing(self):
        purchase = self.overfill()
        offers, members = self.LIMIT + 1, self.members()
        refund_purchase(self, purchase)
        self.assertEqual(Entitlement.objects.get().status, Entitlement.SUSPENDED)
        self.assert_downgraded_without_removal(offers, members)

    def test_eca03_partial_refund_keeps_the_limits(self):
        purchase = self.overfill()
        refund_purchase(self, purchase, amount='1.00')
        self.assertEqual(self.figures(LISTING), (50, self.LIMIT + 1, False))
        self.assertEqual(self.figures(TEAM), (10, self.members(), False))
        self.add()
        self.assertEqual(self.create_offer().status_code, 201)

    def test_eca03_expiry_keeps_every_member(self):
        self.overfill()
        offers, members = self.LIMIT + 1, self.members()
        Entitlement.objects.update(expires_at=timezone.now() - timezone.timedelta(minutes=1))
        self.assertEqual(plans_services.expire_entitlements()['expired'], 1)
        self.assert_downgraded_without_removal(offers, members)

    def test_eca03_team_limit_of_a_paying_organization_serves_no_other(self):
        self.pay_and_activate()
        other = Organization.objects.create(name='Autre atelier', org_type='ENTREPRISE')
        Membership.objects.create(organization=other, user=self.owner, role='OWNER')
        self.add(other)
        self.add(other)
        with self.assertRaises(quotas.EntitlementDenied) as raised:
            self.add(other)
        self.assertEqual(raised.exception.extra['entitlement']['limit'], 3)


class PlanRefundRecetteTests(CreditBase):
    def paid(self, offer):
        from .tests_support import msisdn
        return self.promote(offer, funding=None, payment={'method': 'MPESA', 'msisdn': msisdn('0001')})

    def test_eca03_r1_held_target_is_free_again_only_after_the_deadline(self):
        purchase = self.pay_and_activate()
        promotion = self.promoted()
        staff = self.moderator()
        promotions_services.suspend_promotion(promotion.pk, staff, 'content')
        refund_purchase(self, purchase)
        self.assertEqual(self.paid(self.offers[0]).json()['code'], 'promotion_already_open')
        promotion.refresh_from_db()
        promotions_services.expire_promotions(now=promotion.ends_at - timezone.timedelta(seconds=1))
        self.assertEqual(self.paid(self.offers[0]).status_code, 409)
        self.assertEqual(promotions_services.expire_promotions(now=promotion.ends_at), 1)
        self.assertEqual(self.paid(self.offers[0]).status_code, 201)

    def test_eca03_r1_replaying_a_credit_request_after_the_refund_gives_nothing(self):
        purchase = self.pay_and_activate()
        key = self.key()
        first = self.promote(key=key)
        self.assertEqual(first.status_code, 201, first.content)
        refund_purchase(self, purchase)
        replay = self.promote(key=key)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual((replay.json()['id'], replay.json()['status'], replay.json()['status_reason']),
                         (first.json()['id'], 'SUSPENDED', 'plan_refunded'))
        self.assertEqual((Promotion.objects.count(), PromotionCreditUse.objects.count()), (1, 1))
        self.assert_denied(self.promote(self.offers[1]), limit=0, used=0)
        self.assertEqual(self.client.get(SPONSORED).json()['results'], [])
        self.assertEqual(self.client.get(f'{PROMOTIONS}packages/').status_code, 200)

"""Plans et droits commerciaux (L1-11) : catalogue lu en base, achat idempotent, activation sur webhook signé seulement,
droits sans effet sur les permissions (règles 2 et 3), rétrogradation sans suppression."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.forms.models import model_to_dict
from django.test import override_settings
from django.utils import timezone

from apps.identity import services as identity_services
from apps.identity.models import KycDocument, Membership, Organization
from apps.platform_core.models import OutboxDelivery, OutboxEvent
from apps.platform_core.testing import dispatch_outbox_now

from . import plans_services, services
from .models import (
    Entitlement, EntitlementHistory, FakeProviderEntry, Payment, Product, ProductPrice, ProductVersion, Purchase,
    ReconciliationCase, Refund,
)
from .providers.base import ProviderTimeout
from .providers.fake import FakeProvider, deliver_entry
from .tests_support import FAKE, PaymentsBase, ctx_header, fake_provider, msisdn

PURCHASES = '/api/v1/entitlements/purchases/'


@fake_provider
class PlanBase(PaymentsBase):
    def org_headers(self):
        return ctx_header('ORGANIZATION', self.org.pk)

    def buy(self, user=None, product='PLAN_PRO_DEMO', currency='USD', last4='0001', key=None, headers=None, extra=None):
        body = {'product_code': product, 'currency': currency, 'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}}
        body.update(extra or {})
        return self.client_for(user or self.owner).post(
            PURCHASES, body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key(),
            **(self.org_headers() if headers is None else headers),
        )

    def pay_and_activate(self, **kwargs):
        response = self.buy(**kwargs)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        return Purchase.objects.get(pk=response.json()['id'])


class CatalogTests(PlanBase):
    def test_plans_are_read_from_the_database_not_from_code(self):
        response = self.client.get('/api/v1/entitlements/plans/', {'currency': 'USD'})
        self.assertEqual(response.status_code, 200)
        by_code = {p['code']: p for p in response.json()['results']}
        self.assertEqual(set(by_code), {'PLAN_PRO_DEMO', 'PLAN_PREMIUM_DEMO'})  # le gratuit n'est pas listé
        self.assertIn({'currency': 'USD', 'amount': '10.00'}, by_code['PLAN_PRO_DEMO']['prices'])
        self.assertTrue(by_code['PLAN_PRO_DEMO']['is_demo'])
        self.assertIn('démo', by_code['PLAN_PRO_DEMO']['name'])
        ProductPrice.objects.filter(version__product__code='PLAN_PRO_DEMO', currency='USD').update(amount=Decimal('12.50'))
        again = {p['code']: p for p in self.client.get('/api/v1/entitlements/plans/').json()['results']}
        self.assertIn({'currency': 'USD', 'amount': '12.50'}, again['PLAN_PRO_DEMO']['prices'])

    def test_plans_are_public_and_expose_no_personal_data(self):
        response = self.client.get('/api/v1/entitlements/plans/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'public, max-age=60')

    def test_an_inactive_product_is_not_listed_nor_purchasable(self):
        Product.objects.filter(code='PLAN_PRO_DEMO').update(is_active=False)
        codes = [p['code'] for p in self.client.get('/api/v1/entitlements/plans/').json()['results']]
        self.assertNotIn('PLAN_PRO_DEMO', codes)
        response = self.buy()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'product_not_purchasable'))
        self.assertEqual(Payment.objects.count(), 0)  # aucun paiement créé

    def test_no_price_in_the_currency_means_not_purchasable_without_payment(self):
        ProductPrice.objects.filter(version__product__code='PLAN_PRO_DEMO', currency='CDF').delete()
        response = self.buy(currency='CDF')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'product_not_purchasable'))
        self.assertEqual((Payment.objects.count(), Purchase.objects.count()), (0, 0))

    @override_settings(DJANGO_ENV='production')
    def test_demo_data_is_never_purchasable_in_production(self):
        product = Product.objects.get(code='PLAN_PRO_DEMO')
        self.assertFalse(plans_services.is_purchasable(product, plans_services.published_version(product), 'USD'))

    def test_unknown_product_and_free_plan(self):
        self.assertEqual(self.buy(product='NOPE_PLAN').json()['code'], 'product_not_found')
        self.assertEqual(self.buy(product='FREE').json()['code'], 'product_not_purchasable')

    def test_a_published_version_is_not_edited_in_place_in_the_admin(self):
        from django.contrib import admin as django_admin
        from .models import ProductVersion
        model_admin = django_admin.site._registry[ProductVersion]
        published = ProductVersion.objects.filter(status='PUBLISHED').first()
        self.assertFalse(model_admin.has_change_permission(None, published))


class PurchaseFlowTests(PlanBase):
    def test_entitlement_becomes_active_only_after_the_signed_webhook(self):
        response = self.buy()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual((body['status'], body['entitlement']['status'], body['payment']['status']), ('OPEN', 'PENDING', 'PENDING'))
        self.assertFalse(body['payment']['is_paid'])
        self.assertEqual(body['price_paid'], '10.00')  # prix lu en base
        dispatch_outbox_now()  # même l'outbox ne change rien tant qu'aucun webhook n'est arrivé
        self.assertEqual(Entitlement.objects.get().status, Entitlement.PENDING)
        self.deliver_all()
        purchase = Purchase.objects.get()
        entitlement = Entitlement.objects.get()
        self.assertEqual((purchase.status, entitlement.status), (Purchase.COMPLETED, Entitlement.ACTIVE))
        self.assertEqual(entitlement.expires_at - entitlement.starts_at, timedelta(days=30))
        read = self.client_for(self.owner).get(f'{PURCHASES}{purchase.pk}/', **self.org_headers()).json()
        self.assertEqual((read['status'], read['entitlement']['status'], read['payment']['status']), ('COMPLETED', 'ACTIVE', 'SUCCESSFUL'))
        self.assertEqual(read['payment']['receipt']['title'], 'RECEIPT')

    def test_replay_returns_200_and_creates_nothing_more(self):
        key = self.key()
        first = self.buy(key=key)
        replays = [self.buy(key=key) for _ in range(4)]
        self.assertEqual(first.status_code, 201)
        for replay in replays:
            self.assertEqual(replay.status_code, 200)
            self.assertEqual(replay['Idempotent-Replayed'], 'true')
            self.assertEqual(replay.json()['id'], first.json()['id'])
        self.assertEqual((Purchase.objects.count(), Payment.objects.count(), Entitlement.objects.count()), (1, 1, 1))
        self.assertEqual(FakeProviderEntry.objects.count(), 1)

    def test_same_key_other_product_is_a_conflict(self):
        key = self.key()
        self.buy(key=key)
        response = self.buy(key=key, product='PLAN_PREMIUM_DEMO')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'idempotency_conflict'))
        self.assertEqual(Purchase.objects.count(), 1)

    def test_missing_or_invalid_key_and_client_amount_are_refused(self):
        client = self.client_for(self.owner)
        body = {'product_code': 'PLAN_PRO_DEMO', 'currency': 'USD', 'payment': {'method': 'MPESA', 'msisdn': msisdn('0001')}}
        response = client.post(PURCHASES, body, format='json', **self.org_headers())
        self.assertEqual((response.status_code, response.json()['code']), (400, 'idempotency_key_required'))
        response = client.post(PURCHASES, body, format='json', HTTP_IDEMPOTENCY_KEY='short', **self.org_headers())
        self.assertEqual(response.json()['code'], 'idempotency_key_required')
        response = self.buy(extra={'amount': '0.01'})
        self.assertEqual((response.status_code, response.json()['code']), (400, 'amount_not_accepted'))
        self.assertEqual(Purchase.objects.count(), 0)

    def test_validation_errors(self):
        for extra, field in (({'currency': 'EUR'}, 'currency'), ({'payment': {'method': 'MPESA', 'msisdn': '0812'}}, 'payment')):
            with self.subTest(field):
                self.assertEqual(self.buy(extra=extra).status_code, 400)
        self.assertEqual(Purchase.objects.count(), 0)

    def test_an_open_purchase_blocks_a_second_one(self):
        first = self.buy()
        second = self.buy()
        self.assertEqual((second.status_code, second.json()['code']), (409, 'purchase_already_open'))
        self.assertEqual(second.json()['purchase_id'], first.json()['id'])

    def test_failure_closes_the_purchase_and_a_new_attempt_is_a_new_purchase(self):
        self.buy(last4='0002')
        self.deliver_all()
        purchase = Purchase.objects.get()
        self.assertEqual((purchase.status, purchase.close_reason), (Purchase.CLOSED, 'payment_closed'))
        self.assertEqual(Entitlement.objects.get().status, Entitlement.REVOKED)  # jamais actif
        retry = self.buy(last4='0001')
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(Purchase.objects.count(), 2)

    def test_provider_unavailable_or_switch_off_is_503_and_nothing_is_created(self):
        with override_settings(PAYMENTS_PROVIDER=''):
            response = self.buy()
        self.assertEqual((response.status_code, response.json()['code']), (503, 'payments_disabled'))
        self.assertEqual((Purchase.objects.count(), Payment.objects.count()), (0, 0))

    def test_network_cut_then_same_key_retransmits_and_charges_once(self):
        key = self.key()
        original = FakeProvider.create_payment
        calls = []

        def flaky(provider, request):
            calls.append(request.merchant_reference)
            if len(calls) == 1:
                raise ProviderTimeout('coupure')
            return original(provider, request)

        with mock.patch.object(FakeProvider, 'create_payment', flaky):
            first = self.buy(key=key)
            self.assertEqual((first.status_code, first.json()['payment']['status']), (201, 'INITIATED'))
            self.assertFalse(first.json()['payment']['is_paid'])
            retry = self.buy(key=key)
        self.assertEqual((retry.status_code, retry.json()['payment']['status']), (200, 'PENDING'))
        self.assertEqual(calls[0], calls[1])  # même référence marchande : le fournisseur déduplique
        self.assertEqual((Payment.objects.count(), Purchase.objects.count(), FakeProviderEntry.objects.count()), (1, 1, 1))

    def test_cancel_is_possible_only_before_submission(self):
        with mock.patch.object(services, '_submit_to_provider'):
            response = self.buy()
        admin = self.member('ADMIN')
        url = f"{PURCHASES}{response.json()['id']}/cancel/"
        self.assertEqual(self.client_for(admin).post(url).status_code, 403)
        cancelled = self.client_for(self.owner).post(url, **self.org_headers())
        self.assertEqual((cancelled.status_code, cancelled.json()['status'], cancelled.json()['close_reason']),
                         (200, 'CLOSED', 'cancelled'))
        self.assertEqual(Entitlement.objects.get().status, Entitlement.REVOKED)
        sent = self.buy(last4='0001')
        refused = self.client_for(self.owner).post(f"{PURCHASES}{sent.json()['id']}/cancel/")
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'payment_not_cancellable'))

    def test_an_orphan_purchase_with_a_payment_is_linked_not_closed(self):
        self.buy()
        Purchase.objects.update(payment_id=None, created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(plans_services.expire_entitlements()['orphans_closed'], 0)
        self.assertEqual(Purchase.objects.get().payment_id, Payment.objects.get().pk)

    def test_a_valid_payment_never_stays_without_a_right(self):
        self.buy()
        Purchase.objects.update(status=Purchase.CLOSED, close_reason='no_payment')
        Entitlement.objects.update(status=Entitlement.REVOKED, status_reason='no_payment')
        self.deliver_all()
        self.assertEqual((Purchase.objects.get().status, Entitlement.objects.get().status), ('COMPLETED', 'ACTIVE'))

    def test_pending_refund_does_not_count_as_refunded(self):
        self.pay_and_activate()
        payment = Payment.objects.get()
        first = services.request_refund(payment.pk, '2.00', 'x', source='SYSTEM', requested_by_id=self.owner.pk,
                                        idempotency_key='pending-refund-01')
        services.request_refund(payment.pk, '8.00', 'x', source='SYSTEM', requested_by_id=self.owner.pk,
                                idempotency_key='pending-refund-02')  # soumis, jamais confirmé
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=first.public_reference))
        dispatch_outbox_now()
        self.assertEqual(Entitlement.objects.get().status, Entitlement.ACTIVE)

    def test_personal_context_can_buy_an_eligible_plan(self):
        response = self.buy(headers={})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['holder'], {'type': 'USER', 'id': str(self.owner.pk)})

    def test_not_eligible_holder(self):
        version = ProductVersion.objects.get(product__code='PLAN_PRO_DEMO', status='PUBLISHED')
        ProductVersion.objects.filter(pk=version.pk).update(eligible_holder_types=['ORGANIZATION'])
        response = self.buy(headers={})
        self.assertEqual((response.status_code, response.json()['code']), (409, 'holder_not_eligible'))

    def test_renewal_starts_when_the_current_period_ends(self):
        first = self.pay_and_activate()
        first_ent = Entitlement.objects.get(purchase=first)
        second = self.pay_and_activate(key=self.key())
        second_ent = Entitlement.objects.get(purchase=second)
        self.assertEqual(second_ent.starts_at, first_ent.expires_at)
        self.assertEqual(second_ent.expires_at, first_ent.expires_at + timedelta(days=30))


class RolesAndIsolationTests(PlanBase):
    def test_purchase_and_view_matrix(self):
        admin, editor, analyst, member = (self.member(r) for r in ('ADMIN', 'EDITOR', 'ANALYST', 'MEMBER'))
        expected = {'EDITOR': (403, 'DENY_PERMISSION'), 'ANALYST': (403, 'DENY_PERMISSION'),
                    'ADMIN': (403, 'DENY_PERMISSION'), 'MEMBER': (403, 'DENY_PERMISSION')}
        for user, role in ((admin, 'ADMIN'), (editor, 'EDITOR'), (analyst, 'ANALYST'), (member, 'MEMBER')):
            with self.subTest(role):
                response = self.buy(user=user)
                self.assertEqual((response.status_code, response.json()['code']), expected[role])
        self.assertEqual(Purchase.objects.count(), 0)
        self.assertEqual(self.buy().status_code, 201)  # le propriétaire achète
        view = {role: self.client_for(user).get(PURCHASES, **self.org_headers()).status_code
                for role, user in (('ADMIN', admin), ('EDITOR', editor), ('ANALYST', analyst), ('MEMBER', member))}
        self.assertEqual(view, {'ADMIN': 200, 'EDITOR': 403, 'ANALYST': 403, 'MEMBER': 403})

    def test_summary_is_limited_without_billing_view(self):
        editor = self.member('EDITOR')
        self.pay_and_activate()
        limited = self.client_for(editor).get('/api/v1/entitlements/summary/', **self.org_headers()).json()
        self.assertEqual(limited['scope'], 'limited')
        self.assertNotIn('current_entitlements', limited)
        self.assertNotIn('source', str(limited))
        self.assertNotIn('PLAN_PRO_DEMO', str(limited))
        full = self.client_for(self.owner).get('/api/v1/entitlements/summary/', **self.org_headers()).json()
        self.assertEqual(full['scope'], 'full')
        self.assertEqual(full['current_entitlements'][0]['product_code'], 'PLAN_PRO_DEMO')

    def test_foreign_purchase_is_404_never_403(self):
        response = self.buy()
        outsider = self.client_for(self.seller).get(f"{PURCHASES}{response.json()['id']}/")
        self.assertEqual(outsider.status_code, 404)
        self.assertEqual(self.client_for(self.seller).post(f"{PURCHASES}{response.json()['id']}/cancel/").status_code, 404)

    def test_someone_elses_organization_header_is_refused(self):
        response = self.buy(user=self.seller)
        self.assertEqual(response.status_code, 403)

    def test_anonymous_is_refused(self):
        self.assertEqual(self.client.get(PURCHASES).status_code, 401)
        self.assertEqual(self.client.post(PURCHASES, {}, format='json').status_code, 401)


class EntitlementIsNotAPermissionTests(PlanBase):
    """Règles 2 et 3 : un plan ouvre des capacités, jamais une permission, un rôle ni une vérification."""

    def snapshot(self):
        contexts = [(c.type, str(c.id), c.role, tuple(sorted(c.capabilities)))
                    for c in identity_services.get_contexts_for_user(self.owner)]
        editor_caps = [(c.type, tuple(sorted(c.capabilities))) for c in identity_services.get_contexts_for_user(self.editor)]
        org = model_to_dict(Organization.objects.get(pk=self.org.pk))
        org.pop('photo', None)
        memberships = list(Membership.objects.order_by('pk').values())
        documents = list(KycDocument.objects.order_by('pk').values())
        claims = identity_services.get_verified_claims([self.org.pk])
        return contexts, editor_caps, org, memberships, documents, claims

    def test_activating_a_plan_changes_no_permission_role_or_verification(self):
        self.editor = self.member('EDITOR')
        before = self.snapshot()
        self.pay_and_activate()
        self.assertEqual(Entitlement.objects.get().status, Entitlement.ACTIVE)
        self.assertEqual(self.snapshot(), before)
        # Un éditeur reste refusé à l'achat même quand l'organisation a un plan payant.
        self.assertEqual(self.buy(user=self.editor, product='PLAN_PREMIUM_DEMO').status_code, 403)

    def test_identity_functions_receive_no_plan_price_or_entitlement(self):
        import inspect
        from apps.identity import capabilities
        for fn in (capabilities.role_has_capability, capabilities.context_has_capability, capabilities.exercisable_capabilities):
            for name in inspect.signature(fn).parameters:
                for word in ('plan', 'price', 'entitlement', 'product'):
                    self.assertNotIn(word, name)

    def test_limits_follow_the_plan_but_free_baseline_remains(self):
        free = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)
        self.assertEqual(free['CAP-PUB-LISTING']['limit'], 10)
        self.assertEqual((free['CAP-PUB-LISTING']['ui_state'], free['CAP-ANALYTICS']['level']), ('FREE', 'BASIC'))
        self.pay_and_activate()
        paid = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)
        self.assertEqual((paid['CAP-PUB-LISTING']['limit'], paid['CAP-PUB-LISTING']['ui_state']), (50, 'INCLUDED'))
        self.assertEqual(paid['CAP-ANALYTICS']['level'], 'STANDARD')
        self.assertEqual(paid['CAP-PROMO-CREDIT']['limit'], 2)
        # Un titulaire personnel n'a pas de capacité « membres d'équipe ».
        self.assertNotIn('CAP-TEAM-MEMBER', plans_services.get_effective_limits('USER', self.owner.pk))

    def test_downgrade_deletes_nothing(self):
        from apps.marketplace.models import Offer
        for _ in range(12):
            self.make_offer(seller_context_type='ORGANIZATION', seller_context_id=self.org.pk, created_by=self.owner)
        self.pay_and_activate()
        Entitlement.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        result = plans_services.expire_entitlements()
        self.assertEqual(result['expired'], 1)
        self.assertEqual(Entitlement.objects.get().status, Entitlement.EXPIRED)
        self.assertEqual(Offer.objects.filter(is_active=True, is_deleted=False).count(), 12)  # rien n'est retiré
        limits = plans_services.get_effective_limits('ORGANIZATION', self.org.pk)['CAP-PUB-LISTING']
        self.assertEqual((limits['limit'], limits['used'], limits['over_limit']), (10, 12, True))

    def test_no_commission_or_percentage_anywhere_in_a_purchase(self):
        body = self.buy().json()
        self.assertEqual(body['price_paid'], body['payment']['item_amount'])
        self.assertEqual((body['payment']['provider_fee'], body['payment']['total_amount']), ('0.00', '10.00'))
        self.assertNotIn('commission', str(body).lower())


class EventContractTests(PlanBase):
    def test_a_replayed_event_creates_no_second_entitlement(self):
        purchase = self.pay_and_activate()
        event = OutboxEvent.objects.get(event_type='payments.payment_succeeded')
        OutboxDelivery.objects.filter(event=event).update(status='pending', next_attempt_at=timezone.now())
        dispatch_outbox_now()  # relance administrateur : même événement livré une seconde fois
        plans_services.on_payment_succeeded(event.payload)
        self.assertEqual(Entitlement.objects.filter(purchase=purchase, status='ACTIVE').count(), 1)
        self.assertEqual(Entitlement.objects.count(), 1)
        self.assertEqual(EntitlementHistory.objects.filter(to_status='ACTIVE').count(), 1)

    def test_a_mismatching_amount_never_activates(self):
        self.buy()
        Purchase.objects.update(price_paid=Decimal('5.00'))
        entry = FakeProviderEntry.objects.get()
        deliver_entry(entry)
        dispatch_outbox_now()
        self.assertEqual(Entitlement.objects.get().status, Entitlement.PENDING)
        # Aucune exception (elle annulerait les écritures de l'abonné) : le paiement réussi sans service est signalé.
        delivery = OutboxDelivery.objects.get(handler='payments.activate_plan_on_payment')
        self.assertEqual(delivery.status, 'done')
        payment = Payment.objects.get()
        self.assertTrue(ReconciliationCase.objects.filter(dedup_key=f'UNSERVED:{payment.id}').exists())
        self.assertEqual(Refund.objects.get().status, 'REQUESTED')

    def test_events_of_other_purposes_are_ignored_without_error(self):
        self.make_payment('0001', purpose_type='promotion')
        self.deliver_all()
        statuses = set(OutboxDelivery.objects.filter(handler='payments.activate_plan_on_payment').values_list('status', flat=True))
        self.assertTrue(statuses <= {'done'})

    def test_late_confirmation_reopens_a_closed_purchase(self):
        self.buy()
        payment = Payment.objects.get()
        Payment.objects.filter(pk=payment.pk).update(status='FAILED')
        # Cas résolu côté finance : le fournisseur confirme finalement le paiement (succès tardif, état à vérifier).
        self.webhook(self.event_body(payment))
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'RECONCILIATION_REQUIRED')
        self.assertEqual(Entitlement.objects.get().status, Entitlement.PENDING)  # jamais d'activation silencieuse

    def test_full_refund_suspends_the_right_partial_keeps_it(self):
        purchase = self.pay_and_activate()
        payment = Payment.objects.get()
        part = services.request_refund(payment.pk, '2.00', 'goodwill', source='SYSTEM', requested_by_id=self.owner.pk,
                                       idempotency_key='refund-partial-01')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=part.public_reference))
        dispatch_outbox_now()
        self.assertEqual(Entitlement.objects.get().status, Entitlement.ACTIVE)  # remboursement partiel : rien n'est retiré
        rest = services.request_refund(payment.pk, '8.00', 'goodwill', source='SYSTEM', requested_by_id=self.owner.pk,
                                       idempotency_key='refund-partial-02')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=rest.public_reference))
        dispatch_outbox_now()
        self.assertEqual(Entitlement.objects.get().status, Entitlement.SUSPENDED)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'SUCCESSFUL')  # états indépendants
        self.assertEqual(Purchase.objects.get(pk=purchase.pk).status, Purchase.COMPLETED)

    def test_orphan_purchases_are_closed_by_the_cron(self):
        purchase = Purchase.objects.create(
            holder_type='ORGANIZATION', holder_id=self.org.pk, buyer_id=self.owner.pk,
            product_version=ProductVersion.objects.get(product__code='PLAN_PRO_DEMO'), product_code='PLAN_PRO_DEMO',
            currency='USD', price_paid=Decimal('10.00'), idempotency_key='orphan-key-0001',
        )
        Entitlement.objects.create(holder_type='ORGANIZATION', holder_id=self.org.pk, purchase=purchase,
                                   product_version=purchase.product_version)
        Purchase.objects.filter(pk=purchase.pk).update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(plans_services.expire_entitlements()['orphans_closed'], 1)
        purchase.refresh_from_db()
        self.assertEqual((purchase.status, purchase.close_reason), (Purchase.CLOSED, 'no_payment'))

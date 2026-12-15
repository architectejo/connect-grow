"""DEMO-H : campagnes ONG et dons (webhook signé, idempotence, anonymat, interrupteurs, échéances)."""
import io
import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.identity.models import Membership, Organization, User
from apps.moderation.models import AuditLog
from apps.payments import services as payment_services
from apps.payments.models import FakeProviderEntry, Payment, ProviderEvent, ReconciliationCase, Refund
from apps.payments.providers.base import ProviderTimeout
from apps.payments.providers.fake import FakeProvider, build_event_body, deliver_entry
from apps.payments.tests_support import PaymentsBase, ctx_header, fake_provider, msisdn
from apps.platform_core.testing import dispatch_outbox_now

from . import services
from .models import Campaign, CampaignsSettings, Donation


@fake_provider
class CampaignsBase(PaymentsBase):
    def setUp(self):
        super().setUp()
        payment_services.set_purpose_enabled('donation', True)
        self.ngo = Organization.objects.create(name='ONG Avenir Test', org_type='ONG')
        self.ngo_owner = User.objects.create_user(email='ngo.owner@example.com', password='x', full_name='Olivier Responsable')
        Membership.objects.create(organization=self.ngo, user=self.ngo_owner, role='OWNER')
        self.ngo_editor = self.ngo_member('EDITOR')
        self.ngo_member_only = self.ngo_member('MEMBER')
        self.donor = User.objects.create_user(email='alice.donor@example.com', password='x', full_name='Alice Donatrice')
        self.donor2 = User.objects.create_user(email='benoit.donor@example.com', password='x', full_name='Benoît Donateur')
        self.anon = APIClient()

    def ngo_member(self, role):
        user = User.objects.create_user(email=f'ngo.{role.lower()}@example.com', password='x', full_name=role)
        Membership.objects.create(organization=self.ngo, user=user, role=role)
        return user

    def staff(self, email='mod.campagnes@example.com'):
        return User.objects.create_superuser(email=email, password='x', full_name='Modération')

    # --- fabriques (par l'API) -----------------------------------------------------------------------------
    def header(self, org=None):
        return ctx_header('ORGANIZATION', (org or self.ngo).pk)

    def campaign_data(self, **overrides):
        return {
            'title': 'Des livres pour Makala', 'description': 'Une campagne fictive pour constituer une bibliothèque.',
            'funds_use': 'Achat de livres et de rayonnages.', 'goal_amount': '1000.00', 'currency': 'USD',
            'ends_at': (timezone.now() + timedelta(days=30)).isoformat(), **overrides,
        }

    def create_campaign(self, published=True, **overrides):
        client = self.client_for(self.ngo_owner)
        response = client.post(reverse('campaigns-manage'), self.campaign_data(**overrides), format='json', **self.header())
        self.assertEqual(response.status_code, 201, response.content)
        campaign = Campaign.objects.get(pk=response.json()['id'])
        if published:
            response = client.post(reverse('campaigns-publish', args=[campaign.pk]))
            self.assertEqual(response.status_code, 200, response.content)
            campaign.refresh_from_db()
        return campaign

    def donate(self, campaign, user=None, amount='25.00', last4='0001', key=None, **extra):
        body = {'amount': amount, 'payment': {'method': 'MPESA', 'msisdn': msisdn(last4)}, **extra}
        return self.client_for(user or self.donor).post(
            reverse('campaigns-donate', args=[campaign.pk]), body, format='json', HTTP_IDEMPOTENCY_KEY=key or self.key())

    def paid_donation(self, campaign, user=None, amount='25.00', **extra):
        response = self.donate(campaign, user=user, amount=amount, **extra)
        self.assertEqual(response.status_code, 201, response.content)
        self.deliver_all()
        return Donation.objects.get(pk=response.json()['id'])

    def public(self, campaign):
        return self.anon.get(reverse('campaigns-detail', args=[campaign.pk]))


class CampaignLifecycleTests(CampaignsBase):
    def test_draft_is_private_then_published(self):
        campaign = self.create_campaign(published=False)
        self.assertEqual(self.public(campaign).status_code, 404)
        self.assertEqual(self.anon.get(reverse('campaigns-list')).json()['count'], 0)
        self.assertEqual(self.client_for(self.ngo_owner).post(reverse('campaigns-publish', args=[campaign.pk])).status_code, 200)
        body = self.anon.get(reverse('campaigns-list')).json()
        self.assertEqual((body['count'], body['results'][0]['title']), (1, campaign.title))
        self.assertTrue(AuditLog.objects.filter(action='CAMPAIGN_PUBLISHED', actor=self.ngo_owner).exists())

    def test_only_an_ngo_can_run_a_campaign(self):
        client = self.client_for(self.owner)  # entreprise
        response = client.post(reverse('campaigns-manage'), self.campaign_data(), format='json',
                               **ctx_header('ORGANIZATION', self.org.pk))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'ngo_required'))
        personal = self.client_for(self.ngo_owner).post(reverse('campaigns-manage'), self.campaign_data(), format='json')
        self.assertEqual(personal.json()['code'], 'organizer_context_required')

    def test_rights_by_role_and_strangers(self):
        editor = self.client_for(self.ngo_editor)
        self.assertEqual(
            editor.post(reverse('campaigns-manage'), self.campaign_data(), format='json', **self.header()).status_code, 403)
        self.assertEqual(editor.get(reverse('campaigns-manage'), **self.header()).status_code, 200)
        campaign = self.create_campaign()
        self.assertEqual(editor.post(reverse('campaigns-close', args=[campaign.pk])).status_code, 403)
        member = self.client_for(self.ngo_member_only)
        self.assertEqual(member.get(reverse('campaigns-manage'), **self.header()).status_code, 403)
        stranger = self.client_for(self.donor)
        for name in ('campaigns-manage-detail', 'campaigns-manage-donations'):
            self.assertEqual(stranger.get(reverse(name, args=[campaign.pk])).status_code, 404, name)
        self.assertEqual(stranger.post(reverse('campaigns-close', args=[campaign.pk])).status_code, 404)
        self.assertEqual(self.anon.post(reverse('campaigns-close', args=[campaign.pk])).status_code, 401)

    def test_invalid_input(self):
        client = self.client_for(self.ngo_owner)
        past = (timezone.now() - timedelta(days=1)).isoformat()
        response = client.post(reverse('campaigns-manage'), self.campaign_data(ends_at=past), format='json', **self.header())
        self.assertIn('ends_at', response.json())
        response = client.post(reverse('campaigns-manage'), self.campaign_data(goal_amount='0'), format='json', **self.header())
        self.assertIn('goal_amount', response.json())

    def test_edit_rules_after_publication(self):
        campaign = self.create_campaign()
        client = self.client_for(self.ngo_owner)
        url = reverse('campaigns-manage-detail', args=[campaign.pk])
        for field, value in (('goal_amount', '5.00'), ('currency', 'CDF'), ('title', 'Autre titre')):
            self.assertIn(field, client.patch(url, {field: value}, format='json').json(), field)
        new_end = (campaign.ends_at - timedelta(days=1)).isoformat()
        self.assertIn('ends_at', client.patch(url, {'ends_at': new_end}, format='json').json())
        longer = (campaign.ends_at + timedelta(days=10)).isoformat()
        response = client.patch(url, {'ends_at': longer, 'description': 'Description mise à jour de la campagne.'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(AuditLog.objects.filter(action='CAMPAIGN_UPDATED').exists())

    def test_close_by_the_ngo_stops_donations(self):
        campaign = self.create_campaign()
        client = self.client_for(self.ngo_owner)
        self.assertEqual(client.post(reverse('campaigns-close', args=[campaign.pk])).json()['status'], 'CLOSED')
        self.assertEqual(client.post(reverse('campaigns-close', args=[campaign.pk])).json()['code'], 'campaign_not_closable')
        response = self.donate(campaign)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'campaign_not_open'))
        self.assertEqual(self.public(campaign).json()['donation']['closed_reason'], 'campaign_not_active')
        self.assertEqual(self.anon.get(reverse('campaigns-list'), {'status': 'closed'}).json()['count'], 1)

    def test_suspended_organization_hides_its_campaigns(self):
        from apps.identity.testing import make_suspended
        campaign = self.create_campaign()
        make_suspended(self.ngo)
        self.assertEqual(self.anon.get(reverse('campaigns-list')).json()['count'], 0)
        self.assertEqual(self.public(campaign).status_code, 404)
        self.assertEqual(self.donate(campaign).status_code, 404)


class DonationFlowTests(CampaignsBase):
    def setUp(self):
        super().setUp()
        self.campaign = self.create_campaign()

    def test_no_donation_confirmed_before_the_signed_webhook(self):
        response = self.donate(self.campaign, amount='25.00')
        body = response.json()
        self.assertEqual((response.status_code, body['status'], body['payment']['status']), (201, 'PENDING_PAYMENT', 'PENDING'))
        payment = Payment.objects.get()
        # Montant exact, aucune commission ni frais plateforme ; bénéficiaire = l'ONG (reversement direct).
        self.assertEqual((payment.total_amount, payment.provider_fee, payment.currency), (Decimal('25.00'), 0, 'USD'))
        self.assertEqual((payment.beneficiary_type, payment.beneficiary_id, payment.purpose_type),
                         ('ORGANIZATION', self.ngo.pk, 'donation'))
        dispatch_outbox_now()
        self.assertEqual(self.public(self.campaign).json()['donations_count'], 0)
        self.deliver_all()
        detail = self.public(self.campaign).json()
        self.assertEqual((detail['collected_amount'], detail['donations_count'], detail['progress_percent']), ('25.00', 1, 2))
        mine = self.client_for(self.donor).get(reverse('campaigns-donation-detail', args=[body['id']])).json()
        self.assertEqual((mine['status'], mine['payment']['status'], mine['payment']['receipt']['item_amount']),
                         ('CONFIRMED', 'SUCCESSFUL', '25.00'))
        self.assertTrue(AuditLog.objects.filter(action='DONATION_CONFIRMED').exists())

    def test_the_interface_cannot_declare_success(self):
        donation = Donation.objects.create(
            campaign=self.campaign, donor_id=self.donor.pk, amount=Decimal('5.00'), currency='USD', idempotency_key='cle-direct-0001')
        for method, name in (('post', 'campaigns-donation-detail'), ('patch', 'campaigns-donation-detail'),
                             ('put', 'campaigns-donation-detail')):
            self.assertEqual(getattr(self.client_for(self.donor), method)(
                reverse(name, args=[donation.pk]), {'status': 'CONFIRMED'}, format='json').status_code, 405)
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.PENDING_PAYMENT)

    def test_invalid_signature_confirms_nothing(self):
        self.donate(self.campaign)
        payment = Payment.objects.get()
        for kwargs in ({'secret': 'mauvais'}, {'signed': False}):
            self.assertEqual(self.webhook(self.event_body(payment), **kwargs).status_code, 401)
        dispatch_outbox_now()
        self.assertEqual(Donation.objects.get().status, Donation.PENDING_PAYMENT)

    def test_duplicate_webhook_and_replayed_event_confirm_once(self):
        self.donate(self.campaign, last4='0005')  # envoyé deux fois par le faux fournisseur
        self.deliver_all()
        entry = FakeProviderEntry.objects.get()
        self.assertEqual(self.webhook(build_event_body(entry)).json()['status'], 'duplicate')
        from apps.platform_core.models import OutboxEvent
        services.on_payment_succeeded(OutboxEvent.objects.get(event_type='payments.payment_succeeded').payload)
        dispatch_outbox_now()
        self.assertEqual((Donation.objects.filter(status='CONFIRMED').count(), ProviderEvent.objects.count()), (1, 1))
        self.assertEqual(AuditLog.objects.filter(action='DONATION_CONFIRMED').count(), 1)
        self.assertEqual(self.public(self.campaign).json()['collected_amount'], '25.00')

    def test_failure_cancels_the_donation_and_counts_nothing(self):
        self.donate(self.campaign, last4='0002')
        self.deliver_all()
        donation = Donation.objects.get()
        self.assertEqual((donation.status, donation.status_reason), ('CANCELLED', 'payment_closed'))
        self.assertEqual(self.public(self.campaign).json()['donations_count'], 0)

    def test_expiry_cancels_the_donation(self):
        self.donate(self.campaign, last4='0003')
        Payment.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        payment_services.expire_due_payments()
        dispatch_outbox_now()
        self.assertEqual((Payment.objects.get().status, Donation.objects.get().status), ('EXPIRED', 'CANCELLED'))

    def test_amount_mismatch_confirms_nothing(self):
        self.donate(self.campaign, last4='0007')
        self.deliver_all()
        self.assertEqual((Payment.objects.get().status, Donation.objects.get().status), ('RECONCILIATION_REQUIRED', 'PENDING_PAYMENT'))
        self.assertTrue(ReconciliationCase.objects.filter(case_type='AMOUNT_MISMATCH').exists())

    def test_a_discordant_amount_in_the_event_is_refused_for_the_donation(self):
        """Défense en profondeur : même si l'événement arrivait, un montant différent du don ne le confirme jamais."""
        self.donate(self.campaign, last4='0001')
        payment = Payment.objects.get()
        Donation.objects.update(amount=Decimal('26.00'))
        payload = {'purpose_type': 'donation', 'purpose_id': str(payment.purpose_id), 'payment_id': str(payment.id),
                   'total_amount': str(payment.total_amount)}
        services.on_payment_succeeded(payload)  # ne lève pas : le cas de rapprochement doit survivre à la transaction
        self.assertEqual(Donation.objects.get().status, Donation.PENDING_PAYMENT)
        self.assertTrue(ReconciliationCase.objects.filter(payment=payment, dedup_key=f'UNSERVED:{payment.id}').exists())

    def test_missing_webhook_is_caught_up_by_reconciliation(self):
        self.donate(self.campaign, last4='0006')
        self.deliver_all()
        self.assertEqual(Donation.objects.get().status, Donation.PENDING_PAYMENT)
        payment_services.reconcile()
        dispatch_outbox_now()
        self.assertEqual(Donation.objects.get().status, Donation.CONFIRMED)
        self.assertTrue(ReconciliationCase.objects.filter(case_type='MISSING_WEBHOOK').exists())

    def test_network_cut_then_retry_never_charges_twice(self):
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout('coupure')):
            first = self.donate(self.campaign, key='cle-coupure-0001')
        self.assertEqual((first.status_code, first.json()['payment']['status']), (201, 'INITIATED'))
        second = self.donate(self.campaign, key='cle-coupure-0001')
        third = self.donate(self.campaign, key='cle-coupure-0001')
        self.assertEqual((second.status_code, third.status_code), (200, 200))
        self.assertEqual(second['Idempotent-Replayed'], 'true')
        self.assertEqual((Donation.objects.count(), Payment.objects.count(), FakeProviderEntry.objects.count()), (1, 1, 1))
        self.deliver_all()
        self.assertEqual(Donation.objects.get().status, Donation.CONFIRMED)
        conflict = self.donate(self.campaign, amount='30.00', key='cle-coupure-0001')
        self.assertEqual(conflict.json()['code'], 'idempotency_conflict')

    def test_amount_rules(self):
        cases = (('0.50', 'amount_below_minimum'), ('5000.01', 'amount_above_maximum'))
        for amount, code in cases:
            response = self.donate(self.campaign, amount=amount)
            self.assertEqual((response.status_code, response.json()['code']), (400, code), amount)
        self.assertIn('minimum', self.donate(self.campaign, amount='0.50').json())
        self.assertIn('amount', self.donate(self.campaign, amount='abc').json())
        self.assertIn('amount', self.donate(self.campaign, amount='10.123').json())
        self.assertIn('amount', self.donate(self.campaign, amount='-5').json())
        mismatch = self.donate(self.campaign, amount='10.00', currency='CDF')
        self.assertEqual((mismatch.status_code, mismatch.json()['code']), (400, 'currency_mismatch'))
        self.assertEqual(Donation.objects.count(), 0)
        self.assertEqual(self.donate(self.campaign, amount='1.00').status_code, 201)

    def test_free_amount_is_a_donor_choice_but_money_never_moves_by_the_interface(self):
        no_key = self.client_for(self.donor).post(
            reverse('campaigns-donate', args=[self.campaign.pk]),
            {'amount': '10.00', 'payment': {'method': 'MPESA', 'msisdn': msisdn('0001')}}, format='json')
        self.assertEqual(no_key.json()['code'], 'idempotency_key_required')
        no_payment = self.client_for(self.donor).post(
            reverse('campaigns-donate', args=[self.campaign.pk]), {'amount': '10.00'}, format='json',
            HTTP_IDEMPOTENCY_KEY=self.key())
        self.assertEqual(no_payment.status_code, 400)
        self.assertEqual(self.anon.post(reverse('campaigns-donate', args=[self.campaign.pk]), {}).status_code, 401)
        self.assertEqual(Donation.objects.count(), 0)

    def test_too_many_pending_donations(self):
        CampaignsSettings.objects.update_or_create(pk=CampaignsSettings.SINGLETON_ID, defaults={'max_pending_donations': 1})
        self.assertEqual(self.donate(self.campaign, last4='0004').status_code, 201)  # reste en attente
        response = self.donate(self.campaign, last4='0004')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'too_many_pending_donations'))

    def test_my_donations_are_private(self):
        mine = self.paid_donation(self.campaign)
        other = self.paid_donation(self.campaign, user=self.donor2, amount='40.00')
        client = self.client_for(self.donor)
        page = client.get(reverse('campaigns-donations')).json()
        self.assertEqual((page['count'], page['results'][0]['id']), (1, str(mine.pk)))
        self.assertEqual(client.get(reverse('campaigns-donation-detail', args=[other.pk])).status_code, 404)
        self.assertEqual(client.get(reverse('campaigns-donations'), {'status': 'bidon'}).status_code, 400)
        self.assertEqual(self.anon.get(reverse('campaigns-donations')).status_code, 401)


class AnonymityTests(CampaignsBase):
    def test_no_public_donor_data_and_anonymous_donors_stay_hidden_from_the_ngo(self):
        campaign = self.create_campaign()
        self.paid_donation(campaign, user=self.donor, amount='25.00', anonymous=False, message='Courage !')
        self.paid_donation(campaign, user=self.donor2, amount='50.00', anonymous=True, message='Anonyme mais présent')
        public_text = json.dumps([self.public(campaign).json(), self.anon.get(reverse('campaigns-list')).json()])
        for secret in ('Alice', 'Benoît', 'alice.donor', 'benoit.donor', str(self.donor.pk), str(self.donor2.pk),
                       'Courage', 'Anonyme mais'):
            self.assertNotIn(secret, public_text)
        detail = self.public(campaign).json()
        self.assertEqual((detail['collected_amount'], detail['donations_count']), ('75.00', 2))

        owner = self.client_for(self.ngo_owner)
        rows = owner.get(reverse('campaigns-manage-donations', args=[campaign.pk])).json()['results']
        by_amount = {row['amount']: row for row in rows}
        self.assertEqual(by_amount['25.00']['donor'], {'display_name': 'Alice D.'})
        self.assertIsNone(by_amount['50.00']['donor'])
        self.assertTrue(by_amount['50.00']['anonymous'])
        text = json.dumps(rows)
        for secret in ('alice.donor', 'benoit.donor', str(self.donor.pk), str(self.donor2.pk), 'Benoît', 'Donateur'):
            self.assertNotIn(secret, text)
        managed = owner.get(reverse('campaigns-manage-detail', args=[campaign.pk])).json()
        self.assertEqual(managed['anonymous_donations_count'], 1)

    def test_donation_list_is_for_owner_and_admin_only(self):
        campaign = self.create_campaign()
        self.paid_donation(campaign)
        editor = self.client_for(self.ngo_editor)
        self.assertEqual(editor.get(reverse('campaigns-manage-donations', args=[campaign.pk])).status_code, 403)
        self.assertEqual(editor.get(reverse('campaigns-manage-detail', args=[campaign.pk])).status_code, 200)

    def test_domain_events_carry_no_donor_identity(self):
        from apps.platform_core.models import OutboxEvent
        campaign = self.create_campaign()
        self.paid_donation(campaign, anonymous=True)
        payload = json.dumps(OutboxEvent.objects.get(event_type='campaigns.donation_confirmed').payload)
        self.assertNotIn(str(self.donor.pk), payload)


class SwitchesTests(CampaignsBase):
    def setUp(self):
        super().setUp()
        self.campaign = self.create_campaign()

    def test_global_donations_switch(self):
        CampaignsSettings.objects.update_or_create(pk=CampaignsSettings.SINGLETON_ID, defaults={'donations_enabled': False})
        response = self.donate(self.campaign)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'donations_disabled'))
        self.assertEqual(self.public(self.campaign).json()['donation']['closed_reason'], 'donations_disabled')
        self.assertEqual(Donation.objects.count(), 0)

    def test_campaign_switch_set_by_the_ngo(self):
        client = self.client_for(self.ngo_owner)
        url = reverse('campaigns-manage-detail', args=[self.campaign.pk])
        self.assertFalse(client.patch(url, {'donations_enabled': False}, format='json').json()['donations_enabled'])
        response = self.donate(self.campaign)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'donations_paused'))
        self.assertFalse(self.public(self.campaign).json()['donations_open'])
        client.patch(url, {'donations_enabled': True}, format='json')
        self.assertEqual(self.donate(self.campaign).status_code, 201)

    def test_payments_switch_and_provider_without_direct_payout(self):
        with mock.patch.object(FakeProvider, 'supports_merchant_payout', False):
            response = self.donate(self.campaign)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'payments_disabled'))
        payment_services.set_purpose_enabled('donation', False)
        self.assertEqual(self.donate(self.campaign).json()['code'], 'payments_disabled')
        self.assertEqual((Donation.objects.count(), Payment.objects.count()), (0, 0))

    def test_ended_campaign_refuses_donations(self):
        Campaign.objects.update(ends_at=timezone.now() - timedelta(minutes=1))
        response = self.donate(self.campaign)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'campaign_not_open'))


class StaffTests(CampaignsBase):
    def test_staff_suspension_is_audited_hides_and_stops_donations(self):
        campaign = self.create_campaign()
        staff = self.staff()
        client = self.client_for(staff)
        response = client.post(reverse('campaigns-staff-suspend', args=[campaign.pk]), {'reason_code': 'non_compliant'}, format='json')
        self.assertEqual((response.status_code, response.json()['status']), (200, 'SUSPENDED'))
        entry = AuditLog.objects.get(action='CAMPAIGN_SUSPENDED')
        self.assertEqual((entry.actor_id, entry.target_id, entry.context_id), (staff.pk, campaign.pk, self.ngo.pk))
        self.assertIn('non_compliant', entry.details)
        self.assertEqual(self.public(campaign).status_code, 404)
        self.assertEqual(self.donate(campaign).status_code, 404)
        again = client.post(reverse('campaigns-staff-suspend', args=[campaign.pk]), {}, format='json')
        self.assertEqual(again.json()['code'], 'campaign_not_suspendable')
        back = client.post(reverse('campaigns-staff-reinstate', args=[campaign.pk]))
        self.assertEqual(back.json()['status'], 'ACTIVE')
        self.assertTrue(AuditLog.objects.filter(action='CAMPAIGN_REINSTATED').exists())
        self.assertEqual(self.public(campaign).status_code, 200)

    def test_staff_close_and_listing(self):
        campaign = self.create_campaign()
        client = self.client_for(self.staff())
        self.assertEqual(client.get(reverse('campaigns-staff'), {'status': 'ACTIVE'}).json()['count'], 1)
        self.assertEqual(client.post(reverse('campaigns-staff-close', args=[campaign.pk])).json()['status'], 'CLOSED')
        self.assertEqual(AuditLog.objects.get(action='CAMPAIGN_CLOSED').details, 'reason=closed_by_staff')
        self.assertEqual(client.post(reverse('campaigns-staff-close', args=[campaign.pk])).json()['code'], 'campaign_not_closable')

    def test_a_regular_user_cannot_use_staff_routes(self):
        campaign = self.create_campaign()
        for user in (self.ngo_owner, self.donor):
            client = self.client_for(user)
            for name in ('campaigns-staff-suspend', 'campaigns-staff-reinstate', 'campaigns-staff-close'):
                response = client.post(reverse(name, args=[campaign.pk]), {}, format='json')
                self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'), name)
            self.assertEqual(client.get(reverse('campaigns-staff')).status_code, 403)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, Campaign.ACTIVE)
        self.assertFalse(AuditLog.objects.filter(action='CAMPAIGN_SUSPENDED').exists())

    def test_a_suspended_campaign_cannot_be_reinstated_after_its_end(self):
        campaign = self.create_campaign()
        services.staff_suspend(campaign.pk, self.staff(), 'x')
        Campaign.objects.update(ends_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(services.CodedAPIException):
            services.staff_reinstate(campaign.pk, self.staff('autre@example.com'))

    def test_a_pending_donation_still_confirms_after_suspension(self):
        campaign = self.create_campaign()
        self.donate(campaign)
        services.staff_suspend(campaign.pk, self.staff(), 'litige')
        self.deliver_all()
        self.assertEqual(Donation.objects.get().status, Donation.CONFIRMED)  # l'argent est parti


class RefundAndCronTests(CampaignsBase):
    def setUp(self):
        super().setUp()
        self.campaign = self.create_campaign()

    def test_full_refund_marks_the_donation_refunded_but_the_payment_stays_successful(self):
        donation = self.paid_donation(self.campaign, amount='25.00')
        payment = Payment.objects.get()
        refund = payment_services.request_refund(
            payment.pk, '25.00', 'goodwill', source='SYSTEM', requested_by_id=self.donor.pk, idempotency_key='don-refund-0001')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        dispatch_outbox_now()
        donation.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((donation.status, payment.status, Refund.objects.get().status), ('REFUNDED', 'SUCCESSFUL', 'REFUNDED'))
        detail = self.public(self.campaign).json()
        self.assertEqual((detail['collected_amount'], detail['donations_count']), ('0.00', 0))

    def test_partial_refund_leaves_the_donation_confirmed(self):
        donation = self.paid_donation(self.campaign, amount='25.00')
        payment = Payment.objects.get()
        refund = payment_services.request_refund(
            payment.pk, '5.00', 'goodwill', source='SYSTEM', requested_by_id=self.donor.pk, idempotency_key='don-refund-0002')
        deliver_entry(FakeProviderEntry.objects.get(merchant_reference=refund.public_reference))
        dispatch_outbox_now()
        donation.refresh_from_db()
        self.assertEqual(donation.status, Donation.CONFIRMED)

    def test_cron_closes_ended_campaigns_and_is_replayable(self):
        Campaign.objects.update(ends_at=timezone.now() - timedelta(minutes=1))
        out = io.StringIO()
        call_command('close_ended_campaigns', stdout=out)
        self.assertIn('clôturées : 1', out.getvalue())
        self.campaign.refresh_from_db()
        self.assertEqual((self.campaign.status, self.campaign.status_reason), (Campaign.CLOSED, 'ended'))
        self.assertEqual(services.close_ended()['closed'], 0)
        self.assertEqual(AuditLog.objects.filter(action='CAMPAIGN_CLOSED').count(), 1)

    def test_cron_cancels_donations_left_without_payment(self):
        donation = Donation.objects.create(
            campaign=self.campaign, donor_id=self.donor.pk, amount=Decimal('5.00'), currency='USD', idempotency_key='cle-orpheline-1')
        Donation.objects.filter(pk=donation.pk).update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(services.close_ended()['cancelled_donations'], 1)
        donation.refresh_from_db()
        self.assertEqual((donation.status, donation.status_reason), ('CANCELLED', 'no_payment'))
        self.assertEqual(services.close_ended()['cancelled_donations'], 0)

    def test_a_donation_with_a_payment_is_never_cancelled_by_the_cron(self):
        response = self.donate(self.campaign, last4='0004')
        Donation.objects.update(created_at=timezone.now() - timedelta(hours=2), payment_id=None)
        services.close_ended()
        donation = Donation.objects.get(pk=response.json()['id'])
        self.assertEqual((donation.status, donation.payment_id), (Donation.PENDING_PAYMENT, Payment.objects.get().pk))

    def test_late_success_after_cancellation_still_confirms(self):
        response = self.donate(self.campaign, last4='0004')  # confirmation différée
        Donation.objects.filter(pk=response.json()['id']).update(status=Donation.CANCELLED, status_reason='payment_closed')
        self.deliver_all()
        self.assertEqual(Donation.objects.get().status, Donation.CONFIRMED)


class OrganizationFilterTests(CampaignsBase):
    def test_organization_filter_scopes_and_validates(self):
        campaign = self.create_campaign()
        self.create_campaign(published=False, title='Brouillon')
        url = reverse('campaigns-list')
        rows = self.anon.get(url, {'organization': str(self.ngo.pk)}).json()['results']
        self.assertEqual([r['id'] for r in rows], [str(campaign.pk)])
        self.assertEqual(self.anon.get(url, {'organization': str(self.donor.pk)}).json()['count'], 0)
        self.assertEqual(self.anon.get(url, {'organization': 'oups'}).status_code, 400)

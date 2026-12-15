"""Recette QA-L2 : campagne publiée par une ONG, don confirmé par webhook signé, anonymat."""
from unittest import mock

from django.urls import reverse

from apps.payments.models import FakeProviderEntry, Payment
from apps.payments.providers.base import ProviderTimeout
from apps.payments.providers.fake import FakeProvider
from apps.platform_core.testing import dispatch_outbox_now

from . import tests as base
from .models import Donation


class DonationJourneyTests(base.CampaignsBase):
    def test_QAL2_visitor_then_donation_anonymous(self):
        campaign = self.create_campaign()
        detail = self.anon.get(reverse('campaigns-detail', args=[campaign.pk]))
        self.assertEqual(detail.json()['collected_amount'], '0.00')
        url = reverse('campaigns-donate', args=[campaign.pk])
        self.assertEqual(self.anon.post(url, {}, format='json').status_code, 401)

        key = self.key()
        with mock.patch.object(FakeProvider, 'create_payment', side_effect=ProviderTimeout('coupure')):
            first = self.donate(campaign, key=key, anonymous=True, message='Courage')
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.json()['status'], 'PENDING_PAYMENT')
        self.assertEqual(self.anon.get(reverse('campaigns-detail', args=[campaign.pk])).json()['collected_amount'], '0.00')
        replay = self.donate(campaign, key=key, anonymous=True, message='Courage')
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual((Donation.objects.count(), Payment.objects.count(), FakeProviderEntry.objects.count()), (1, 1, 1))

        body = self.event_body(Payment.objects.get())
        self.assertEqual(self.webhook(body, secret='faux').status_code, 401)
        self.assertEqual(Donation.objects.get().status, 'PENDING_PAYMENT')
        self.webhook(body)
        self.webhook(body)
        dispatch_outbox_now()

        public = self.anon.get(reverse('campaigns-detail', args=[campaign.pk]))
        self.assertEqual((public.json()['collected_amount'], public.json()['donations_count']), ('25.00', 1))
        for secret in ('Alice', 'Courage', 'alice.donor'):
            self.assertNotIn(secret, public.content.decode())
        received = self.client_for(self.ngo_owner).get(reverse('campaigns-manage-donations', args=[campaign.pk]))
        self.assertIsNone(received.json()['results'][0]['donor'])
        self.assertNotIn('Alice', received.content.decode())
        self.assertEqual(self.client_for(self.ngo_editor).get(
            reverse('campaigns-manage-donations', args=[campaign.pk])).status_code, 403)
        donation_url = reverse('campaigns-donation-detail', args=[Donation.objects.get().pk])
        self.assertEqual(self.client_for(self.donor2).get(donation_url).status_code, 404)
        self.assertTrue(self.client_for(self.donor).get(donation_url).json()['payment']['is_paid'])

    def test_QAL2_invalid_amounts_and_closed_campaign(self):
        campaign = self.create_campaign()
        for amount in ('0', '-5', 'abc', '0.50', '999999.00', ''):
            response = self.donate(campaign, amount=amount)
            self.assertEqual(response.status_code, 400, (amount, response.content))
        self.client_for(self.ngo_owner).post(reverse('campaigns-close', args=[campaign.pk]))
        self.assertEqual(self.donate(campaign).json()['code'], 'campaign_not_open')
        self.assertEqual(Donation.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

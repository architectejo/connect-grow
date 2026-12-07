"""Commande `seed_demo` : exécutable, idempotente, réservée au développement."""
import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from apps.campaigns.models import Campaign, Donation
from apps.events.models import Event, Ticket, TicketOrder
from apps.follows.models import Follow, Post
from apps.identity.models import Membership, Organization
from apps.marketplace.models import ContactEvent, Offer, OfferImage
from apps.messaging.models import Message
from apps.payments.models import Payment, Promotion, ProviderEvent
from apps.reviews.models import Review
from apps.subscriptions.models import Subscription, SubscriptionCharge, SubscriptionPlan
from apps.visibility.models import DailySponsoredCounter, DailyVisibilityCounter

PASSWORD = 'Mot-de-passe-demo-42'
NO_PROVIDER = {'PAYMENTS_PROVIDER': '', 'PAYMENTS_ALLOW_FAKE_PROVIDER': False}
FAKE_PROVIDER = {
    'PAYMENTS_PROVIDER': 'fake', 'PAYMENTS_ALLOW_FAKE_PROVIDER': True,
    'PAYMENTS_FAKE_WEBHOOK_SECRET': 'secret-de-test', 'PAYMENTS_FAKE_AUTO_DELIVER': False,
}
COUNTED = (
    get_user_model(), Organization, Membership, Offer, OfferImage, Post, Follow, ContactEvent, Message, Review,
    DailyVisibilityCounter, DailySponsoredCounter, Payment, ProviderEvent, Promotion,
    Event, Ticket, TicketOrder, Campaign, Donation, SubscriptionPlan, Subscription, SubscriptionCharge,
)


def _run(**options):
    out = io.StringIO()
    call_command('seed_demo', stdout=out, days=2, **options)
    return out.getvalue()


def _counts():
    return {model.__name__: model.objects.count() for model in COUNTED}


class SeedDemoTests(TestCase):
    @override_settings(DEBUG=False)
    def test_refused_without_debug(self):
        with self.assertRaises(CommandError):
            _run(password=PASSWORD)
        self.assertFalse(Offer.objects.exists())

    @override_settings(DEBUG=True, **NO_PROVIDER)
    def test_weak_password_is_refused(self):
        with self.assertRaises(CommandError):
            _run(password='123')
        self.assertFalse(get_user_model().objects.exists())

    @override_settings(DEBUG=True, **NO_PROVIDER)
    def test_promotions_skipped_without_fake_provider_and_password_generated_once(self):
        output = _run()
        self.assertIn("Promotions sautées", output)
        self.assertFalse(Promotion.objects.exists())
        password = output.split("notez-le) : ")[1].split()[0]
        user = get_user_model().objects.get(email='demo.alice@example.com')
        self.assertTrue(user.check_password(password))

        second = _run()
        self.assertNotIn(password, second)
        user.refresh_from_db()
        self.assertTrue(user.check_password(password))

    @override_settings(DEBUG=True, **FAKE_PROVIDER)
    def test_runs_twice_without_duplicates(self):
        output = _run(password=PASSWORD)
        self.assertNotIn(PASSWORD, output)
        first = _counts()

        self.assertEqual(first['Organization'], 5)
        self.assertTrue(20 <= first['Offer'] <= 30)
        self.assertEqual(first['Review'], 9)
        self.assertEqual(
            set(Membership.objects.values_list('role', flat=True)),
            {'OWNER', 'ADMIN', 'EDITOR', 'ANALYST', 'MEMBER'},
        )
        self.assertEqual(Offer.objects.filter(is_active=True, seller_is_public=True).count(), first['Offer'])
        self.assertTrue(Offer.objects.filter(is_quote_only=True).exists())
        self.assertEqual(set(Offer.objects.values_list('currency', flat=True)), {'USD', 'CDF'})
        # Promotions actives par le vrai parcours : webhook signé reçu pour chaque paiement.
        self.assertEqual(sorted(Promotion.objects.values_list('status', flat=True)), ['ACTIVE', 'ACTIVE'])
        self.assertEqual(ProviderEvent.objects.filter(payment__purpose_type='promotion').count(), 2)
        # Billets (DEMO-D) : payants émis par le webhook signé, gratuits émis directement.
        self.assertTrue(4 <= first['Event'] <= 6)
        self.assertEqual((first['TicketOrder'], first['Ticket']), (5, 7))
        self.assertEqual(set(TicketOrder.objects.values_list('status', flat=True)), {'CONFIRMED'})
        self.assertEqual(ProviderEvent.objects.filter(payment__purpose_type='ticket').count(), 3)
        # Historique des emplacements sponsorisés : une ligne par jour depuis le démarrage, pour chaque promotion.
        self.assertEqual(first['DailySponsoredCounter'], 2 * 11)
        # Campagnes ONG, dons et abonnements (DEMO-H) : dons et périodes confirmés par le webhook signé.
        self.assertEqual((first['Campaign'], first['Donation'], first['SubscriptionPlan']), (3, 4, 3))
        self.assertEqual(sorted(Campaign.objects.values_list('status', flat=True)), ['ACTIVE', 'ACTIVE', 'DRAFT'])
        self.assertEqual(set(Donation.objects.values_list('status', flat=True)), {'CONFIRMED'})
        self.assertEqual(ProviderEvent.objects.filter(payment__purpose_type='donation').count(), 4)
        self.assertEqual((first['Subscription'], first['SubscriptionCharge']), (4, 4))
        self.assertEqual(set(Subscription.objects.values_list('status', flat=True)), {'ACTIVE'})
        self.assertEqual(ProviderEvent.objects.filter(payment__purpose_type='subscription').count(), 4)
        self.assertEqual(set(Payment.objects.values_list('status', flat=True)), {'SUCCESSFUL'})

        second = _run(password=PASSWORD)
        self.assertEqual(_counts(), first)
        self.assertNotIn('impossible', second)

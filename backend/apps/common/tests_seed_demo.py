"""Commande `seed_demo` : exécutable, idempotente, réservée au développement."""
import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from datetime import timedelta

from apps.campaigns.models import Campaign, Donation
from apps.events.models import Event, EventCategory, Ticket, TicketOrder
from apps.follows.models import Follow, Post
from apps.geo.models import GeoConsent, GeoPoint
from apps.common import demo_data
from apps.identity import legal
from apps.identity.models import KycDocument, LegalAcceptance, Membership, Organization
from apps.marketplace.models import ContactEvent, Offer, OfferImage
from apps.messaging.models import Message
from apps.payments.models import Payment, Promotion, ProviderEvent
from apps.notifications.models import PushSubscription
from apps.platform_core.features import get_all
from apps.reviews.models import Review
from apps.social.models import SocialConnection, SocialPost
from apps.support.models import SupportTicket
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
    EventCategory, Event, Ticket, TicketOrder, Campaign, Donation, SubscriptionPlan, Subscription, SubscriptionCharge,
    GeoPoint, GeoConsent, SocialConnection, SocialPost, SupportTicket, PushSubscription, KycDocument,
    LegalAcceptance,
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
        # Aucune équipe de démonstration ne dépasse le socle gratuit (quota `CAP-TEAM-MEMBER`, ECA-03 Q3).
        self.assertNotIn('non ajouté', output)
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
        # Catégories semées, et chaque événement de démonstration porte la sienne (ECA-06-S1, demande D1).
        self.assertGreater(first['EventCategory'], 0)
        self.assertEqual(
            {e.title: e.category.slug for e in Event.objects.select_related('category')},
            {spec['title']: spec['category'] for spec in demo_data.EVENTS},
        )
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

        # Modules récents (DEMO-4).
        self.assertGreaterEqual(first['GeoPoint'], 20)
        self.assertTrue(GeoConsent.objects.get(user_id=get_user_model().objects.get(email='demo.alice@example.com').pk).granted)
        self.assertEqual(first['SocialConnection'], 1)
        self.assertEqual(SocialPost.objects.filter(status='FAILED').count(), 1)
        self.assertTrue(SocialPost.objects.filter(status='SENT').exists())
        self.assertEqual(sorted(SupportTicket.objects.values_list('status', flat=True)), ['OPEN', 'RESOLVED'])
        self.assertEqual(first['PushSubscription'], 1)
        self.assertTrue(first['KycDocument'] >= 3)
        self.assertEqual(set(KycDocument.objects.values_list('status', flat=True)), {'VALIDE'})
        # Échéances variées dont une proche (DEMO-6).
        soon = timezone.now() + timedelta(days=30)
        expiries = list(KycDocument.objects.exclude(expires_at=None).values_list('expires_at', flat=True))
        self.assertEqual(len(expiries), first['KycDocument'])
        self.assertTrue(any(timezone.now() < e < soon for e in expiries))
        self.assertGreater(len(set(expiries)), 2)
        self.assertTrue(all(item['enabled'] for item in get_all()))
        staff = get_user_model().objects.get(email='demo.support@example.com')
        self.assertTrue(staff.has_perm('support.add_supportmessage'))
        self.assertTrue(get_user_model().objects.get(email='demo.finance@example.com').groups.filter(name='Finance').exists())

        admin = get_user_model().objects.get(email='demo.admin@example.com')
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.groups.filter(name='Administrateur').exists())
        self.assertTrue(admin.has_perm('platform_core.change_featureflag'))

        # Textes légaux en vigueur acceptés par chaque compte de démo, comme à l'inscription (ECA-04).
        self.assertEqual(first['LegalAcceptance'], 2 * len(demo_data.ACCOUNTS))
        self.assertEqual(set(LegalAcceptance.objects.values_list('source', flat=True)), {'seed'})
        for key in demo_data.ACCOUNTS:
            user = get_user_model().objects.get(email=f'demo.{key}@{demo_data.EMAIL_DOMAIN}')
            self.assertTrue(legal.get_acceptance_status(user)['up_to_date'], key)

        # Événements semés avant les catégories : complétés ; un annulé est signalé, sans être modifié.
        cancelled = Event.objects.get(title=demo_data.EVENTS[0]['title'])
        Event.objects.filter(pk=cancelled.pk).update(status=Event.CANCELLED)
        Event.objects.update(category=None)
        second = _run(password=PASSWORD)
        self.assertEqual(_counts(), first)
        self.assertIn(f"Catégorie de l'événement « {cancelled.title} » non renseignée", second)
        self.assertEqual(list(Event.objects.filter(category=None)), [cancelled])
        self.assertNotIn('impossible', second)

"""Billetterie coupée par le personnel (interrupteurs de `platform_core`) : la fiche ne propose plus un achat que l'API
refuserait."""
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.platform_core import features

from . import services
from .models import EventsSettings, TicketOrder
from .tests import EventsBase


class TicketingSwitchTests(EventsBase):
    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.kind = self.add_type(self.event, price='0')

    def managed(self, event=None):
        client, header = self.organizer()
        if event:
            return client.get(reverse('events-manage-detail', args=[event.pk])).json()
        return client.get(reverse('events-manage'), **header).json()['results'][0]

    def assert_available(self, expected):
        public = self.anon.get(reverse('events-detail', args=[self.event.pk])).json()
        self.assertEqual(
            [body['ticketing_available'] for body in (public, self.managed(self.event), self.managed())], [expected] * 3)

    def test_a_switch_turned_off_closes_the_sale_everywhere_then_reopens_it(self):
        for switch in ('ticketing', 'events'):
            with self.subTest(switch=switch):
                self.assert_available(True)
                features.set_enabled(switch, False)
                self.assert_available(False)
                orders = TicketOrder.objects.count()
                response = self.buy(self.kind)
                self.assertEqual((response.status_code, response.json()), (403, {
                    'code': 'feature_disabled', 'detail': "Cette fonctionnalité est momentanément indisponible."}))
                self.assertEqual(TicketOrder.objects.count(), orders)
                features.set_enabled(switch, True)
                self.assert_available(True)
                self.assertEqual(self.buy(self.kind).status_code, 201)

    def test_the_setting_of_the_module_and_the_other_switches(self):
        features.set_enabled('campaigns', False)
        self.assert_available(True)
        EventsSettings.objects.update_or_create(pk=EventsSettings.SINGLETON_ID, defaults={'ticketing_enabled': False})
        self.assert_available(False)

    def test_the_switches_read_are_those_that_block_an_order(self):
        """Un interrupteur ajouté à la garde centrale doit l'être ici aussi, sinon la fiche mentirait de nouveau."""
        path = reverse('events-order-create', args=[self.event.pk])
        self.assertEqual(sorted(services.ORDER_SWITCHES), sorted(features.feature_for_path(path, 'POST')))

    def switch_reads(self, client, url, header=None, **params):
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(client.get(url, params, **(header or {})).status_code, 200)
        return sum(features.FeatureFlag._meta.db_table in query['sql'] for query in queries)

    def test_the_switches_are_read_once_per_page_and_never_for_the_cards(self):
        self.create_event()
        month = f'{timezone.localtime(self.event.starts_at):%Y-%m}'
        client, header = self.organizer()
        self.assertEqual(self.switch_reads(self.anon, reverse('events-list')), 0)
        self.assertEqual(self.switch_reads(self.anon, reverse('events-calendar'), city=str(self.city.pk), month=month), 0)
        self.assertEqual(self.switch_reads(self.anon, reverse('events-detail', args=[self.event.pk])), 1)
        self.assertEqual(self.switch_reads(client, reverse('events-manage'), header), 1)  # deux événements affichés

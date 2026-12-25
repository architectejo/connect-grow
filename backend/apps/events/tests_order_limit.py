"""ECA-17b : la fiche publique annonce la quantité que l'achat accepte réellement."""
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import EventsSettings
from .serializers import EventPresenter
from .tests import EventsBase


class PublicOrderLimitTests(EventsBase):
    """Maximum par commande (3) abaissé sous le plafond d'un type déjà créé (5)."""

    def setUp(self):
        super().setUp()
        self.event = self.create_event()
        self.add_type(self.event, price='0', name='Large', max_per_order=5)
        self.add_type(self.event, price='0', name='Petit', max_per_order=2)
        EventsSettings.objects.update_or_create(
            pk=EventsSettings.SINGLETON_ID, defaults={'max_tickets_per_order': 3})

    def caps(self, body):
        return {kind['name']: kind['max_per_order'] for kind in body['ticket_types']}

    def settings_reads(self, call):
        table = connection.ops.quote_name(EventsSettings._meta.db_table)
        with CaptureQueriesContext(connection) as queries:
            call()
        return sum(f'FROM {table}' in query['sql'] for query in queries.captured_queries)

    def test_public_page_announces_the_quantity_really_accepted(self):
        body = self.anon.get(reverse('events-detail', args=[self.event.pk])).json()
        self.assertEqual(self.caps(body), {'Large': 3, 'Petit': 2})
        large = self.event.ticket_types.get(name='Large')
        self.assertEqual(self.buy(large, quantity=4).status_code, 400)
        self.assertEqual(self.buy(large, quantity=3).status_code, 201)

    def test_the_organizer_keeps_the_cap_of_the_type(self):
        client, header = self.organizer()
        expected = {'Large': 5, 'Petit': 2}
        self.assertEqual(self.caps(client.get(reverse('events-manage-detail', args=[self.event.pk])).json()), expected)
        rows = client.get(reverse('events-manage'), **header).json()['results']
        self.assertEqual(self.caps(rows[0]), expected)

    def test_the_organizer_knows_the_cap_of_a_new_type_before_creating_it(self):
        client, header = self.organizer()
        url = reverse('events-manage-detail', args=[self.event.pk])
        for default, maximum, expected in ((2, 10, 2), (8, 4, 4)):  # le second dépasse le maximum général
            with self.subTest(default=default, maximum=maximum):
                EventsSettings.objects.update(default_max_per_order=default, max_tickets_per_order=maximum)
                announced = client.get(url).json()['default_max_per_order']
                created = self.add_type(self.event, name=f'Nouveau {default}')
                self.assertEqual((announced, created.max_per_order), (expected, expected))
        self.assertEqual(client.get(reverse('events-manage'), **header).json()['results'][0]['default_max_per_order'], 4)
        self.assertNotIn('default_max_per_order', self.anon.get(reverse('events-detail', args=[self.event.pk])).json())
        self.assertNotIn('default_max_per_order', self.anon.get(reverse('events-list')).json()['results'][0])

    def test_the_organizer_list_reads_the_settings_no_more_for_two_events(self):
        client, header = self.organizer()

        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(client.get(reverse('events-manage'), **header).status_code, 200)
            return len(captured)
        one = queries()
        self.add_type(self.create_event(title='Second concert'), max_per_order=1)
        self.assertEqual(queries(), one)

    def test_settings_are_read_once_per_page_and_never_for_lists(self):
        request = RequestFactory().get('/')  # hors requête HTTP : le mémo des réglages ne masque aucune relecture
        self.assertEqual(self.settings_reads(lambda: EventPresenter(request, [self.event]).detail(self.event)), 1)
        month = f'{timezone.localtime(self.event.starts_at):%Y-%m}'
        for name, params in (('events-list', {}), ('events-calendar', {'city': self.city.slug, 'month': month})):
            def call():
                self.assertEqual(self.anon.get(reverse(name), params).json()['count'], 1)
            self.assertEqual(self.settings_reads(call), 0, name)

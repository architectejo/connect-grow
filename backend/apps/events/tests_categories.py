"""ECA-06-S1 : catégories d'événements (référentiel, filtre public, choix de l'organisateur, back-office, semis)."""
import uuid
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib import admin
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import City, Commune
from apps.identity.models import User
from apps.moderation.models import AuditLog
from apps.platform_core.models import OutboxEvent

from . import services
from .models import Event, EventCategory, TicketType
from .tests import EventsBase

LIST, CALENDAR, CATEGORIES = reverse('events-list'), reverse('events-calendar'), reverse('events-categories')


class CategoriesBase(EventsBase):
    def setUp(self):
        super().setUp()
        self.culture = EventCategory.objects.create(name='Culture', position=20)
        self.sport = EventCategory.objects.create(name='Sport', position=10)
        self.closed = EventCategory.objects.create(name='Interne', position=5, is_active=False)

    def default_category(self):
        return self.culture  # aucune catégorie en plus dans les listes attendues

    def create_event_without_category(self, **overrides):
        """Événement publié avant les catégories : l'API ne permet plus d'en publier un."""
        event = self.create_event(**overrides)
        Event.objects.filter(pk=event.pk).update(category=None)
        event.refresh_from_db()
        return event

    def deactivate(self, category):
        category.is_active = False
        category.save()

    def patch(self, event, user=None, **body):
        return self.client_for(user or self.owner).patch(
            reverse('events-manage-detail', args=[event.pk]), body, format='json')

    def assert_field_error(self, response, field, message=None):
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(field, response.json())
        if message:
            self.assertEqual(response.json()[field], [message])


class PublicCategoriesTests(CategoriesBase):
    def test_active_categories_in_the_configured_order(self):  # CA-1
        first = EventCategory.objects.create(name='Atelier', position=10, description='Séminaire, formation')
        body = self.anon.get(CATEGORIES).json()
        self.assertEqual(body, {'count': 3, 'next': None, 'previous': None, 'results': [
            {'id': str(first.pk), 'name': 'Atelier', 'slug': 'atelier', 'description': 'Séminaire, formation'},
            {'id': str(self.sport.pk), 'name': 'Sport', 'slug': 'sport', 'description': ''},
            {'id': str(self.culture.pk), 'name': 'Culture', 'slug': 'culture', 'description': ''},
        ]})

    def test_the_list_is_paginated_public_and_read_only(self):
        self.assertEqual(len(self.anon.get(CATEGORIES, {'page_size': 1}).json()['results']), 1)
        self.assertEqual(self.anon.get(CATEGORIES, HTTP_AUTHORIZATION='Bearer perime').status_code, 200)
        self.assertEqual(self.client_for(self.owner).post(CATEGORIES, {'name': 'X'}, format='json').status_code, 405)

    def test_an_event_without_category_stays_readable(self):  # CA-7
        event = self.create_event_without_category()
        self.assertIsNone(event.category_id)
        detail = self.anon.get(reverse('events-detail', args=[event.pk]))
        self.assertEqual((detail.status_code, detail.json()['category']), (200, None))
        self.assertIsNone(self.anon.get(LIST).json()['results'][0]['category'])

    def test_card_detail_calendar_and_managed_event_carry_the_category(self):
        event = self.create_event(category_id=str(self.culture.pk))
        expected = {'id': str(self.culture.pk), 'name': 'Culture', 'slug': 'culture'}
        client, header = self.organizer()
        month = f'{timezone.localtime(event.starts_at):%Y-%m}'
        calendar = self.anon.get(CALENDAR, {'city': str(self.city.pk), 'month': month})
        for card in (
                self.anon.get(LIST).json()['results'][0], self.anon.get(reverse('events-detail', args=[event.pk])).json(),
                calendar.json()['days'][0]['events'][0],
                client.get(reverse('events-manage'), **header).json()['results'][0],
                client.get(reverse('events-manage-detail', args=[event.pk])).json()):
            self.assertEqual(card['category'], expected)


class CategoryFilterTests(CategoriesBase):
    def setUp(self):
        super().setUp()
        self.concert = self.create_event(title='Concert gratuit', category_id=str(self.culture.pk))
        self.paid = self.create_event(title='Concert payant', category_id=str(self.culture.pk), commune_id=None)
        self.add_type(self.paid)
        self.race = self.create_event(title='Course à pied', category_id=str(self.sport.pk))
        self.plain = self.create_event_without_category(title='Sans catégorie')
        self.month = f'{timezone.localtime(self.concert.starts_at):%Y-%m}'

    def titles(self, **params):
        response = self.anon.get(LIST, params)
        self.assertEqual(response.status_code, 200, response.content)
        return {event['title'] for event in response.json()['results']}

    def calendar_titles(self, **params):
        response = self.anon.get(CALENDAR, {'city': str(self.city.pk), 'month': self.month, **params})
        self.assertEqual(response.status_code, 200, response.content)
        return {event['title'] for day in response.json()['days'] for event in day['events']}

    def test_list_and_calendar_filter_by_id_or_slug(self):  # CA-8
        concerts = {'Concert gratuit', 'Concert payant'}
        for value in (str(self.culture.pk), 'culture', 'Culture'):
            self.assertEqual(self.titles(category=value), concerts, value)
            self.assertEqual(self.calendar_titles(category=value), concerts, value)
        self.assertEqual(self.titles(category=''), concerts | {'Course à pied', 'Sans catégorie'})

    def test_the_filter_combines_with_the_others(self):  # CA-8
        other_city = City.objects.create(name='Ville Vide')
        Commune.objects.create(city=other_city, name='Commune Vide')
        for params, expected in (
                ({'free': 'true'}, {'Concert gratuit'}), ({'free': 'false'}, {'Concert payant'}),
                ({'commune': str(self.commune.pk)}, {'Concert gratuit'}), ({'city': other_city.slug}, set()),
                ({'city': self.city.slug, 'month': self.month}, {'Concert gratuit', 'Concert payant'}),
                ({'month': '2020-01'}, set()), ({'when': 'past'}, set())):
            self.assertEqual(self.titles(category='culture', **params), expected, params)
        self.assertEqual(self.calendar_titles(category='culture', free='true'), {'Concert gratuit'})
        self.assertEqual(self.calendar_titles(category='culture', commune=str(self.commune.pk)), {'Concert gratuit'})

    def test_an_inactive_category_can_still_be_filtered(self):
        self.deactivate(self.sport)
        self.assertEqual(self.titles(category='sport'), {'Course à pied'})
        self.assertEqual(self.titles(category=str(self.sport.pk)), {'Course à pied'})

    def test_an_unknown_category_is_refused(self):  # CA-9
        for value in ('inconnue', str(uuid.uuid4())):
            self.assert_field_error(self.anon.get(LIST, {'category': value}), 'category', "Catégorie inconnue.")
            self.assert_field_error(self.anon.get(CALENDAR, {'city': str(self.city.pk), 'category': value}), 'category',
                                    "Catégorie inconnue.")


class QueryCountTests(CategoriesBase):
    """CA-10 : égalité stricte entre 20 et 40 événements affichés."""

    def add_events(self, count, categories):
        start = timezone.now() + timedelta(days=5)
        events = Event.objects.bulk_create([Event(
            organizer_context_type='ORGANIZATION', organizer_context_id=self.org.pk, created_by_id=self.owner.pk,
            title=f'Événement {rank}', description='Description de test', city_id=self.city.pk,
            commune_id=self.commune.pk, venue_name='Salle', starts_at=start, ends_at=start + timedelta(hours=2),
            status=Event.PUBLISHED, published_at=timezone.now(), category=categories[rank % len(categories)],
        ) for rank in range(count)])
        TicketType.objects.bulk_create([
            TicketType(event=event, name='Standard', price=0, currency='USD', quota=10, max_per_order=5)
            for event in events])

    def cost(self, url, shown, **params):
        with CaptureQueriesContext(connection) as queries:
            body = self.anon.get(url, params).json()
        self.assertEqual(len(body['results']) if 'results' in body else body['count'], shown)
        return len(queries)

    def costs(self, shown, shown_in_category):
        calendar = {'city': str(self.city.pk), 'month': f'{timezone.localtime(timezone.now() + timedelta(days=5)):%Y-%m}'}
        return [
            self.cost(LIST, shown, page_size=100), self.cost(LIST, shown_in_category, page_size=100, category='culture'),
            self.cost(CALENDAR, shown, **calendar),
            self.cost(CALENDAR, shown_in_category, category='culture', **calendar)]

    def test_the_number_of_queries_does_not_depend_on_the_number_of_events(self):
        self.add_events(20, [self.culture, self.sport])
        twenty = self.costs(20, 10)
        self.add_events(20, [self.culture, self.sport])
        self.assertEqual(self.costs(40, 20), twenty)

    def test_categories_cost_one_query_per_page(self):
        self.add_events(20, [self.culture, self.sport])
        with_categories = self.cost(LIST, 20)
        Event.objects.update(category=None)
        self.assertEqual(with_categories, self.cost(LIST, 20) + 1)


class OrganizerChoiceTests(CategoriesBase):
    def test_an_inactive_or_unknown_category_cannot_be_chosen(self):  # CA-6
        client, header = self.organizer()
        draft = self.create_event(published=False, category_id=str(self.sport.pk))
        for value, message in (
                (str(self.closed.pk), "Cette catégorie n'est plus proposée : choisissez-en une autre."),
                (str(uuid.uuid4()), "Catégorie inconnue."), ('culture', None)):
            created = client.post(reverse('events-manage'), self.event_data(category_id=value), format='json', **header)
            self.assert_field_error(created, 'category_id', message)
            self.assert_field_error(self.patch(draft, category_id=value), 'category_id', message)
        self.assertEqual(Event.objects.count(), 1)
        draft.refresh_from_db()
        self.assertEqual(draft.category_id, self.sport.pk)

    def test_a_draft_without_category_cannot_be_published(self):  # CA-5
        draft = self.create_event(published=False, category_id=None)
        url, client = reverse('events-publish', args=[draft.pk]), self.client_for(self.owner)
        outbox = OutboxEvent.objects.filter(event_type='events.event_published')
        self.assert_field_error(client.post(url), 'category_id', "Choisissez une catégorie avant de publier.")
        draft.refresh_from_db()
        self.assertEqual((draft.status, draft.published_at), (Event.DRAFT, None))
        self.assertFalse(AuditLog.objects.filter(action='EVENT_PUBLISHED', target_id=draft.pk).exists())
        self.assertFalse(outbox.exists())
        self.assertEqual(self.patch(draft, category_id=str(self.culture.pk)).status_code, 200)
        self.assertEqual(client.post(url).status_code, 200)
        self.assertEqual(outbox.count(), 1)

    def test_the_category_is_checked_after_the_state_and_the_organizer(self):
        client = self.client_for(self.owner)
        published = self.create_event_without_category()
        response = client.post(reverse('events-publish', args=[published.pk]))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'event_not_publishable'))
        draft = self.create_event(published=False, category_id=None)
        with mock.patch('apps.identity.services.is_seller_context_public', return_value=False):
            response = client.post(reverse('events-publish', args=[draft.pk]))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'organizer_not_public'))

    def test_an_event_keeps_a_category_deactivated_since(self):  # CA-6
        event = self.create_event(category_id=str(self.sport.pk))
        self.deactivate(self.sport)
        self.assertEqual(self.patch(event, venue_name='Autre salle').status_code, 200)
        same = self.patch(event, venue_name='Troisième salle', category_id=str(self.sport.pk))
        self.assertEqual((same.status_code, same.json()['category']['slug']), (200, 'sport'))
        self.assertEqual(self.patch(event, category_id=str(self.culture.pk)).json()['category']['slug'], 'culture')
        self.assert_field_error(self.patch(event, category_id=str(self.sport.pk)), 'category_id')  # quittée : perdue

    def test_a_draft_whose_category_was_deactivated_can_be_published(self):
        draft = self.create_event(published=False, category_id=str(self.sport.pk))
        self.deactivate(self.sport)
        response = self.client_for(self.owner).post(reverse('events-publish', args=[draft.pk]))
        self.assertEqual((response.status_code, response.json()['category']['slug']), (200, 'sport'))

    def test_a_draft_can_drop_its_category_but_a_published_event_cannot(self):
        draft = self.create_event(published=False, category_id=str(self.culture.pk))
        self.assertIsNone(self.patch(draft, category_id=None).json()['category'])
        event = self.create_event(category_id=str(self.culture.pk))
        self.assert_field_error(self.patch(event, category_id=None), 'category_id')
        event.refresh_from_db()
        self.assertEqual(event.category_id, self.culture.pk)

    def test_an_event_older_than_the_categories_stays_editable(self):  # CA-7
        event = self.create_event_without_category()
        self.assertIsNone(self.patch(event, venue_name='Autre salle', category_id=None).json()['category'])
        self.assertEqual(self.patch(event, category_id=str(self.culture.pk)).json()['category']['slug'], 'culture')
        details = AuditLog.objects.filter(action='EVENT_UPDATED', target_id=event.pk).first().details
        self.assertEqual(details, 'fields=category_id')

    def test_a_form_with_a_photo_field_accepts_an_empty_category(self):
        """L'écran envoie du multipart dès qu'il y a une photo : le champ vide vaut « aucune catégorie »."""
        client, header = self.organizer()
        for value, expected in (('', None), (str(self.culture.pk), self.culture.pk)):
            data = self.event_data(category_id=value)
            response = client.post(reverse('events-manage'), data, format='multipart', **header)
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(Event.objects.get(pk=response.json()['id']).category_id, expected)

    def test_rights_are_those_of_the_event(self):
        event = self.create_event(category_id=str(self.culture.pk))
        body = {'category_id': str(self.sport.pk)}
        self.assertEqual(self.patch(event, user=self.editor, **body).status_code, 200)
        self.assertEqual(self.patch(event, user=self.analyst, **body).status_code, 403)
        self.assertEqual(self.patch(event, user=self.fan, **body).status_code, 404)
        url = reverse('events-manage-detail', args=[event.pk])
        self.assertEqual(self.anon.patch(url, body, format='json').status_code, 401)


class BackOfficeTests(CategoriesBase):
    ADD, INDEX = reverse('admin:events_eventcategory_add'), reverse('admin:events_eventcategory_changelist')

    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user(
            email='personnel@example.com', password='x', full_name='Agent', is_staff=True)
        self.staff.user_permissions.set(
            Permission.objects.filter(content_type__app_label='events', codename__endswith='_eventcategory'))
        self.back_office = Client()
        self.back_office.force_login(self.staff)

    def form(self, **values):
        return {'name': 'Culture', 'description': '', 'position': 20, 'is_active': 'on', **values}

    def change(self, category, **values):
        data = {key: value for key, value in self.form(**values).items() if value is not None}
        return self.back_office.post(reverse('admin:events_eventcategory_change', args=[category.pk]), data)

    def delete(self, category):
        return self.back_office.post(
            reverse('admin:events_eventcategory_delete', args=[category.pk]), {'post': 'yes'})

    def details(self, action):
        return list(AuditLog.objects.filter(action=action, actor=self.staff).values_list('details', flat=True))

    def names(self):
        return [row['name'] for row in self.anon.get(CATEGORIES).json()['results']]

    def test_create_rename_and_deactivate_are_visible_at_once_and_audited(self):  # CA-2
        self.assertEqual(self.back_office.post(self.ADD, self.form(name='Fête  de  quartier', slug='')).status_code, 302)
        self.assertEqual(self.names(), ['Sport', 'Culture', 'Fête de quartier'])
        self.assertEqual(self.details('EVENT_CATEGORY_CREATED'), ['Fête de quartier (fete-de-quartier)'])
        self.assertEqual(self.change(self.culture, name='Arts', slug='autre').status_code, 302)
        self.assertEqual(self.names(), ['Sport', 'Arts', 'Fête de quartier'])
        self.assertEqual(self.details('EVENT_CATEGORY_UPDATED'), ["name : 'Culture' -> 'Arts'"])
        self.culture.refresh_from_db()
        self.assertEqual((self.culture.slug, self.culture.name_key), ('culture', 'arts'))  # le slug ne change plus
        self.assertEqual(self.change(self.culture, name='Arts', is_active=None).status_code, 302)
        self.assertEqual(self.names(), ['Sport', 'Fête de quartier'])
        self.assertEqual(self.details('EVENT_CATEGORY_UPDATED')[0], 'is_active : True -> False')

    def test_saving_without_a_change_writes_no_audit_line(self):
        self.assertEqual(self.change(self.culture).status_code, 302)
        self.assertEqual(self.change(self.culture, name=' Culture  ').status_code, 302)
        self.assertEqual(self.details('EVENT_CATEGORY_UPDATED'), [])

    def test_staff_without_the_permission_is_refused(self):
        self.staff.user_permissions.clear()
        self.assertEqual(self.back_office.get(self.INDEX).status_code, 403)
        self.assertEqual(self.back_office.post(self.ADD, self.form(name='Refusée')).status_code, 403)
        self.assertEqual(self.change(self.culture, name='Refusée').status_code, 403)
        self.assertEqual(self.delete(self.culture).status_code, 403)
        self.assertEqual(self.names(), ['Sport', 'Culture'])

    def test_a_duplicate_name_is_refused_whatever_the_case(self):  # CA-3
        EventCategory.objects.create(name='ÉVÉNEMENT')
        for name in ('Culture', 'culture', 'CULTURE', ' culture ', 'événement'):
            response = self.back_office.post(self.ADD, self.form(name=name, slug=''))
            self.assertContains(response, "Une catégorie porte déjà ce nom")
        response = self.change(self.sport, name='CULTURE')
        self.assertContains(response, "Une catégorie porte déjà ce nom")
        self.assertEqual(EventCategory.objects.count(), 4)
        self.assertEqual(self.details('EVENT_CATEGORY_CREATED') + self.details('EVENT_CATEGORY_UPDATED'), [])

    def test_the_database_itself_refuses_a_duplicate_name(self):  # CA-3
        for name in ('CULTURE', ' culture '):
            with self.assertRaises(IntegrityError), transaction.atomic():
                EventCategory.objects.create(name=name, slug='autre')

    def test_a_used_category_cannot_be_deleted_but_can_be_deactivated(self):  # CA-4
        self.create_event(category_id=str(self.culture.pk))
        self.assertEqual(self.delete(self.culture).status_code, 200)  # page « suppression impossible »
        bulk = {'action': 'delete_selected', '_selected_action': [str(self.culture.pk)], 'post': 'yes'}
        self.back_office.post(self.INDEX, bulk)
        self.assertTrue(EventCategory.objects.filter(pk=self.culture.pk).exists())
        self.assertEqual(self.details('EVENT_CATEGORY_DELETED'), [])
        self.assertEqual(self.change(self.culture, is_active=None).status_code, 302)
        self.assertEqual(self.names(), ['Sport'])
        self.assertEqual(self.anon.get(LIST).json()['results'][0]['category']['slug'], 'culture')

    def test_a_bulk_deletion_refused_by_the_database_leaves_no_audit_line(self):
        """Course : un événement prend la catégorie après le contrôle de l'admin, `PROTECT` refuse au dernier moment."""
        self.create_event(category_id=str(self.culture.pk))
        request = RequestFactory().post(self.INDEX)
        request.user = self.staff
        with self.assertRaises(ProtectedError):
            admin.site._registry[EventCategory].delete_queryset(request, EventCategory.objects.all())
        self.assertEqual((EventCategory.objects.count(), self.details('EVENT_CATEGORY_DELETED')), (3, []))

    def test_the_list_of_events_costs_the_same_whatever_their_number(self):
        self.staff.user_permissions.add(Permission.objects.get(codename='view_event'))

        def cost():
            with CaptureQueriesContext(connection) as queries:
                self.assertContains(self.back_office.get(reverse('admin:events_event_changelist')), 'Culture')
            return len(queries)
        self.create_event(category_id=str(self.culture.pk))
        one = cost()
        for _ in range(3):
            self.create_event(category_id=str(self.culture.pk))
        self.assertEqual(cost(), one)

    def test_an_unused_category_is_deleted_and_audited(self):
        self.assertEqual(self.delete(self.culture).status_code, 302)
        self.back_office.post(
            self.INDEX, {'action': 'delete_selected', '_selected_action': [str(self.sport.pk)], 'post': 'yes'})
        self.assertEqual(self.names(), [])
        self.assertEqual(sorted(self.details('EVENT_CATEGORY_DELETED')), ['Culture (culture)', 'Sport (sport)'])


class SlugTests(CategoriesBase):
    def test_a_slug_is_always_unique_and_lower_case(self):
        first = EventCategory.objects.create(name='Arts et culture', slug='Arts')
        second = EventCategory.objects.create(name='Arts')
        nameless = EventCategory.objects.create(name='???')
        self.assertEqual((first.slug, nameless.slug), ('arts', 'categorie'))
        self.assertEqual(second.slug, f'arts-{second.pk.hex[:8]}')

    def test_a_partial_save_of_the_name_carries_its_key(self):
        self.culture.name = 'Arts'
        self.culture.save(update_fields=['name'])
        self.culture.refresh_from_db()
        self.assertEqual(self.culture.name_key, 'arts')

    def test_id_by_slug(self):
        self.assertEqual(services.get_category_id_by_slug('culture'), self.culture.pk)
        self.assertIsNone(services.get_category_id_by_slug('inconnue'))
        self.assertIsNone(services.get_category_id_by_slug(None))


class SeedTests(EventsBase):
    def seed(self):
        out = StringIO()
        call_command('seed_event_categories', stdout=out)
        return out.getvalue()

    def test_seven_active_families_and_two_inactive(self):
        self.assertIn('9 créée(s)', self.seed())
        self.assertEqual(list(EventCategory.objects.values_list('slug', 'position', 'is_active')), [
            ('business-networking', 10, True), ('formation-atelier', 20, True), ('culture-divertissement', 30, True),
            ('communaute-social', 40, True), ('sport-fitness', 50, True), ('religieux-spirituel', 60, True),
            ('cause-association', 70, True), ('prive-familial', 80, False), ('operationnel-restreint', 90, False)])
        self.assertEqual(self.anon.get(CATEGORIES).json()['count'], 7)

    def test_running_it_again_keeps_the_choices_of_the_staff(self):  # CA-11
        EventCategory.objects.create(name='SPORT & FITNESS', slug='sports', position=3)  # créée à la main avant le semis
        self.assertIn('8 créée(s)', self.seed())
        renamed = EventCategory.objects.get(slug='culture-divertissement')
        renamed.name, renamed.position, renamed.is_active = 'Arts & scène', 1, False
        renamed.save()
        self.assertIn(' 0 créée(s)', self.seed())
        self.assertEqual(EventCategory.objects.count(), 9)
        renamed.refresh_from_db()
        self.assertEqual((renamed.name, renamed.position, renamed.is_active), ('Arts & scène', 1, False))

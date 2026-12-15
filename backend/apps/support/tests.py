from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from apps.identity.models import User
from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core.testing import dispatch_outbox_now

from .models import HelpArticle, HelpCategory, SupportSettings, SupportTicket


LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'support-throttle'}}


def client_for(user=None):
    client = APIClient()
    if user:
        client.force_authenticate(user)
    return client


class Base(APITestCase):
    def setUp(self):
        cache.clear()
        call_command('setup_roles', verbosity=0)
        self.alice = User.objects.create_user(email='alice@example.com', password='x', full_name='Alice')
        self.bob = User.objects.create_user(email='bob@example.com', password='x', full_name='Bob')
        self.agent = User.objects.create_user(email='agent@example.com', password='x', full_name='Agent')
        self.agent.groups.add(Group.objects.get(name='Support'))
        self.payload = {'subject': 'Connexion impossible', 'category': 'ACCOUNT', 'body': "Je n'arrive pas à me connecter.",
                        'context': '/connexion', 'error_reference': 'ERR-42'}

    def open_ticket(self, user=None, **extra):
        return client_for(user).post(reverse('support-tickets'), {**self.payload, **extra}, format='json')


class HelpCenterTests(Base):
    def setUp(self):
        super().setUp()
        self.cat = HelpCategory.objects.create(slug='compte', name='Compte')
        self.hidden_cat = HelpCategory.objects.create(slug='cache', name='Cachée', is_active=False)
        self.art = HelpArticle.objects.create(category=self.cat, slug='creer', title='Créer un compte', body='Étapes…', is_published=True, is_faq=True)
        HelpArticle.objects.create(category=self.cat, slug='brouillon', title='Brouillon', body='x')
        HelpArticle.objects.create(category=self.hidden_cat, slug='masque', title='Masqué', body='x', is_published=True)

    def test_public_reading_only_published_in_active_categories(self):
        response = client_for().get(reverse('support-help-articles'))
        self.assertEqual([a['slug'] for a in response.data['results']], ['creer'])
        self.assertEqual(client_for().get(reverse('support-help-article', args=['brouillon'])).status_code, 404)
        self.assertEqual(client_for().get(reverse('support-help-article', args=['masque'])).status_code, 404)
        self.assertEqual(client_for().get(reverse('support-help-article', args=['creer'])).data['body'], 'Étapes…')
        categories = client_for().get(reverse('support-help-categories')).data
        self.assertEqual([(c['slug'], c['article_count']) for c in categories], [('compte', 1)])

    def test_search_and_filters(self):
        url = reverse('support-help-articles')
        self.assertEqual(client_for().get(url, {'q': 'créer'}).data['count'], 1)
        self.assertEqual(client_for().get(url, {'q': 'introuvable'}).data['count'], 0)
        self.assertEqual(client_for().get(url, {'category': 'compte', 'faq': '1'}).data['count'], 1)

    def test_write_methods_refused(self):
        self.assertEqual(client_for(self.alice).post(reverse('support-help-articles'), {}).status_code, 405)

    def test_config_exposes_safety_notice(self):
        data = client_for().get(reverse('support-config')).data
        self.assertIn('mot de passe', data['safety_notice'])
        self.assertIn('ACCOUNT', [c['code'] for c in data['ticket_categories']])


class TicketTests(Base):
    def test_member_opens_lists_and_reads_own_ticket(self):
        response = self.open_ticket(self.alice)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'OPEN')
        self.assertTrue(response.data['reference'].startswith('SUP-'))
        self.assertNotIn('access_token', response.data)
        listing = client_for(self.alice).get(reverse('support-tickets-mine')).data
        self.assertEqual(listing['count'], 1)
        self.assertNotIn('messages', listing['results'][0])
        self.assertNotIn('email', str(listing))
        detail = client_for(self.alice).get(reverse('support-ticket', args=[response.data['id']]))
        self.assertEqual(len(detail.data['messages']), 1)

    def test_isolation_between_users(self):
        ticket_id = self.open_ticket(self.alice).data['id']
        self.assertEqual(client_for(self.bob).get(reverse('support-ticket', args=[ticket_id])).status_code, 404)
        self.assertEqual(client_for(self.bob).post(reverse('support-ticket-messages', args=[ticket_id]), {'body': 'x'}).status_code, 404)
        self.assertEqual(client_for(self.bob).post(reverse('support-ticket-close', args=[ticket_id])).status_code, 404)
        self.assertEqual(client_for(self.bob).get(reverse('support-tickets-mine')).data['count'], 0)

    def test_invalid_input(self):
        self.assertEqual(self.open_ticket(self.alice, body='  ').status_code, 400)
        self.assertEqual(self.open_ticket(self.alice, category='XXX').status_code, 400)
        self.assertEqual(self.open_ticket(self.alice, subject='').status_code, 400)
        self.assertEqual(self.open_ticket(self.alice, body='a' * 5000).status_code, 400)

    def test_visitor_needs_email_and_follows_with_token(self):
        self.assertEqual(self.open_ticket().status_code, 400)
        response = self.open_ticket(email='visiteur@example.com')
        self.assertEqual(response.status_code, 201)
        token, ticket_id = response.data['access_token'], response.data['id']
        url = reverse('support-guest-ticket', args=[ticket_id])
        self.assertEqual(client_for().get(url).status_code, 404)
        self.assertEqual(client_for().get(url, HTTP_X_SUPPORT_TOKEN='faux').status_code, 404)
        self.assertEqual(client_for().get(url, HTTP_X_SUPPORT_TOKEN=token).status_code, 200)
        reply = client_for().post(reverse('support-guest-messages', args=[ticket_id]), {'body': 'Merci'}, HTTP_X_SUPPORT_TOKEN=token)
        self.assertEqual(reply.status_code, 201)
        self.assertEqual(client_for().get(url, HTTP_X_SUPPORT_TOKEN=token).data['messages'][-1]['body'], 'Merci')
        self.assertNotIn(token, SupportTicket.objects.get(pk=ticket_id).guest_token_hash)
        # Un jeton de visiteur ne donne jamais accès à la demande d'un compte.
        member_id = self.open_ticket(self.alice).data['id']
        self.assertEqual(client_for().get(reverse('support-guest-ticket', args=[member_id]), HTTP_X_SUPPORT_TOKEN=token).status_code, 404)

    def test_anonymous_cannot_list(self):
        self.assertEqual(client_for().get(reverse('support-tickets-mine')).status_code, 401)

    def test_open_ticket_limit_per_user_and_per_email(self):
        settings_ = SupportSettings.get_solo()
        settings_.max_open_tickets_per_user = 2
        settings_.max_open_tickets_per_email = 1
        settings_.save()
        self.assertEqual(self.open_ticket(self.alice).status_code, 201)
        self.assertEqual(self.open_ticket(self.alice).status_code, 201)
        refused = self.open_ticket(self.alice)
        self.assertEqual(refused.status_code, 429)
        self.assertEqual(refused.data['code'], 'support_too_many_open')
        self.assertEqual(self.open_ticket(email='v@example.com').status_code, 201)
        self.assertEqual(self.open_ticket(email='V@example.com').status_code, 429)

    @override_settings(CACHES=LOCMEM_CACHE)
    def test_ip_throttle_on_creation(self):
        statuses = [self.open_ticket(email=f'v{i}@example.com').status_code for i in range(12)]
        self.assertEqual(statuses[:10], [201] * 10)
        self.assertEqual(statuses[10], 429)

    def test_close_then_message_refused_and_resolved_reopens(self):
        ticket_id = self.open_ticket(self.alice).data['id']
        client = client_for(self.alice)
        SupportTicket.objects.filter(pk=ticket_id).update(status='RESOLVED')
        self.assertEqual(client.post(reverse('support-ticket-messages', args=[ticket_id]), {'body': 'Toujours là'}).status_code, 201)
        self.assertEqual(SupportTicket.objects.get(pk=ticket_id).status, 'OPEN')
        self.assertEqual(client.post(reverse('support-ticket-close', args=[ticket_id])).data['status'], 'CLOSED')
        refused = client.post(reverse('support-ticket-messages', args=[ticket_id]), {'body': 'x'})
        self.assertEqual((refused.status_code, refused.data['code']), (409, 'support_ticket_closed'))


class StaffTests(Base):
    def setUp(self):
        super().setUp()
        self.ticket_id = self.open_ticket(self.alice, email='ignore@example.com').data['id']
        self.guest_id = self.open_ticket(email='visiteur@example.com').data['id']

    def test_permissions_refused_for_members_and_anonymous(self):
        for method, name, args, data in (
            ('get', 'support-staff-tickets', [], None), ('get', 'support-staff-ticket', [self.ticket_id], None),
            ('post', 'support-staff-reply', [self.ticket_id], {'body': 'x'}),
            ('post', 'support-staff-status', [self.ticket_id], {'status': 'RESOLVED'}),
        ):
            url = reverse(name, args=args)
            self.assertEqual(getattr(client_for(self.alice), method)(url, *([data] if data else []), format='json').status_code, 403, name)
            self.assertEqual(getattr(client_for(), method)(url).status_code, 401, name)

    def test_staff_list_has_no_personal_data_and_detail_shows_guest_email_only(self):
        listing = client_for(self.agent).get(reverse('support-staff-tickets'))
        self.assertEqual(listing.data['count'], 2)
        self.assertNotIn('example.com', str(listing.data))
        self.assertNotIn('guest_email', client_for(self.agent).get(reverse('support-staff-ticket', args=[self.ticket_id])).data)
        self.assertEqual(client_for(self.agent).get(reverse('support-staff-ticket', args=[self.guest_id])).data['guest_email'], 'visiteur@example.com')
        self.assertEqual(client_for(self.agent).get(reverse('support-staff-tickets'), {'status': 'CLOSED'}).data['count'], 0)

    def test_reply_sets_in_progress_audits_and_notifies_the_requester(self):
        response = client_for(self.agent).post(reverse('support-staff-reply', args=[self.ticket_id]), {'body': 'Essayez de réinitialiser.'})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['from_staff'])
        self.assertEqual(SupportTicket.objects.get(pk=self.ticket_id).status, 'IN_PROGRESS')
        self.assertTrue(AuditLog.objects.filter(action='SUPPORT_REPLIED', actor=self.agent).exists())
        dispatch_outbox_now()
        notification = Notification.objects.get(user=self.alice)
        self.assertIn('support', notification.title.lower())
        self.assertNotIn('réinitialiser', notification.content)
        self.assertEqual(Notification.objects.exclude(user=self.alice).count(), 0)
        detail = client_for(self.alice).get(reverse('support-ticket', args=[self.ticket_id])).data
        self.assertEqual([m['from_staff'] for m in detail['messages']], [False, True])

    def test_reply_to_guest_does_not_notify_anyone(self):
        client_for(self.agent).post(reverse('support-staff-reply', args=[self.guest_id]), {'body': 'Bonjour'})
        dispatch_outbox_now()
        self.assertEqual(Notification.objects.count(), 0)

    def test_status_change_audited_notified_and_validated(self):
        url = reverse('support-staff-status', args=[self.ticket_id])
        self.assertEqual(client_for(self.agent).post(url, {'status': 'NOPE'}).status_code, 400)
        self.assertEqual(client_for(self.agent).post(url, {'status': 'RESOLVED'}).data['status'], 'RESOLVED')
        self.assertTrue(AuditLog.objects.filter(action='SUPPORT_STATUS_CHANGED', actor=self.agent).exists())
        dispatch_outbox_now()
        self.assertIn('résolue', Notification.objects.get(user=self.alice).content)
        client_for(self.agent).post(url, {'status': 'CLOSED'})
        self.assertIsNotNone(SupportTicket.objects.get(pk=self.ticket_id).closed_at)
        self.assertEqual(client_for(self.agent).post(reverse('support-staff-reply', args=[self.ticket_id]), {'body': 'x'}).status_code, 409)

    def test_staff_reading_a_ticket_is_audited_without_the_guest_email(self):
        from apps.moderation.models import AuditLog

        client_for(self.agent).get(reverse('support-staff-ticket', args=[self.guest_id]))
        entry = AuditLog.objects.get(action='SUPPORT_TICKET_READ')
        self.assertEqual((entry.actor, str(entry.target_id)), (self.agent, str(self.guest_id)))
        self.assertIn('guest_email_shown=true', entry.details)
        self.assertNotIn('visiteur@example.com', entry.details)

    def test_unknown_ticket_is_404_for_staff(self):
        import uuid
        self.assertEqual(client_for(self.agent).get(reverse('support-staff-ticket', args=[uuid.uuid4()])).status_code, 404)

    def test_support_group_has_no_access_to_accounts(self):
        perms = {p.codename for p in Group.objects.get(name='Support').permissions.all()}
        self.assertNotIn('view_user', perms)
        self.assertIn('change_supportticket', perms)
